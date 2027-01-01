from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris import settings
from lutris.monitored_command import MonitoredCommand
from lutris.runners.commands.flatpak import install_flatpak

FLATPAK_TEMP_DIR = TemporaryDirectory()


class Test_install_flatpak(TestCase):
    def setUp(self) -> None:
        self.tmp_path = Path(FLATPAK_TEMP_DIR.name)
        for module, key, value in [
            (settings, "TMP_DIR", Path(self.tmp_path / "tmp")),
        ]:
            value.mkdir(parents=True, exist_ok=True)
            patcher = patch.object(module, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_install_flatpak_command_is_available(self):
        flatpak_command_started = False
        FLATPAK_APPID = "com.flatpak-game.test"

        def execute_process_wrapper(bound_method):
            """
            Validate that the execute_process command is invoked
            for the flatpak with the specified ID.
            The `echo` command is used instead of `flatpak` as it is
            1. Always available, so test platform systemcan always execute it
            2. Doesn't have side effects, so the test platform isn't modified
            """

            def wrapper(bound_self, command, env=None):
                nonlocal flatpak_command_started
                flatpak_command_started = ("echo" in command) and any([FLATPAK_APPID in arg for arg in command])
                return bound_method(bound_self, command, env)

            return wrapper

        with (
            patch("lutris.util.flatpak.get_command", return_value=["echo"]) as _mock_get_command,
            patch("lutris.util.flatpak.is_sandboxed", return_value=True) as _1,
            patch("lutris.util.flatpak_install.Path.home", return_value=Path(self.tmp_path)) as _2,
            patch.dict("os.environ", {"FLATPAK_ID": "net.lutris.Lutris"}) as _3,
            patch.object(
                MonitoredCommand,
                "execute_process",
                side_effect=execute_process_wrapper(MonitoredCommand.execute_process),
                autospec=True,
            ) as _mock_execute_process,
        ):
            bundle = self.tmp_path / "engine.flatpak"
            bundle.write_bytes(b"bundle")
            flatpak_install_command = install_flatpak(FLATPAK_APPID, str(bundle))
            flatpak_install_command.stop()
            self.assertTrue(flatpak_command_started)
