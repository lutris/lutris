"""Tests that programs started by wineexec() honour the "Command prefix" system option.

See https://github.com/lutris/lutris/issues/4310"""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from lutris.runner_interpreter import get_prefix_command
from lutris.runners.commands import wine as wine_commands
from lutris.util.test_config import setup_test_environment

setup_test_environment()

WINE = "/opt/wine/bin/wine"
SETUP = "/games/setup.exe"


def get_config(prefix_command):
    return {"disable_runtime": True, "prefer_system_libs": True, "prefix_command": prefix_command}


class TestGetPrefixCommand(TestCase):
    def test_unset_option_adds_nothing(self):
        self.assertEqual(get_prefix_command({}), [])
        self.assertEqual(get_prefix_command({"prefix_command": None}), [])
        self.assertEqual(get_prefix_command({"prefix_command": ""}), [])

    def test_quotes_and_variables_are_resolved(self):
        with patch.dict("os.environ", {"SANDBOX_DIR": "/sandbox"}):
            command = get_prefix_command({"prefix_command": "firejail '--private=$SANDBOX_DIR/my games'"})
        self.assertEqual(command, ["firejail", "--private=/sandbox/my games"])


class TestWineCommandPrefix(TestCase):
    def setUp(self):
        self.commands = []
        self.stderr_files = []
        self.runner = SimpleNamespace(
            system_config=get_config("firejail --net=none"),
            get_env=lambda **_kwargs: {},
            get_executable=lambda: WINE,
            prelaunch=lambda _executable: None,
        )

        def record(command, *_args, **_kwargs):
            self.commands.append(command)
            return SimpleNamespace(start=lambda: None)

        def record_blocking(command, **kwargs):
            record(command)
            self.stderr_files.append(kwargs["stderr_file"])
            return "", ""

        # Nothing here may start a real Wine; only the resulting commands matter.
        for patcher in (
            patch.object(wine_commands, "MonitoredCommand", side_effect=record),
            patch.object(wine_commands.system, "execute_with_error", side_effect=record_blocking),
            patch.object(wine_commands, "is_prefix_directory", return_value=True),
            patch.object(wine_commands, "import_runner", return_value=lambda **_kwargs: self.runner),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_setup(self, **kwargs):
        wine_commands.wineexec(SETUP, prefix="/prefix", wine_path=WINE, arch="win64", **kwargs)
        return self.commands[-1]

    def test_setup_program_gets_the_prefix(self):
        # This is how installer scripts run a setup.exe: without a runner or a config
        self.assertEqual(self.run_setup(args="/S"), ["firejail", "--net=none", WINE, SETUP, "/S"])

    def test_blocking_setup_program_gets_the_prefix(self):
        self.assertEqual(self.run_setup(blocking=True), ["firejail", "--net=none", WINE, SETUP])

    def test_game_config_takes_precedence_over_the_runner(self):
        config = SimpleNamespace(system_config=get_config("nice"))
        self.assertEqual(self.run_setup(config=config), ["nice", WINE, SETUP])

    def test_no_prefix_leaves_the_command_alone(self):
        self.runner.system_config = get_config("")
        self.assertEqual(self.run_setup(), [WINE, SETUP])

    def test_umu_runs_inside_the_prefix(self):
        with (
            patch.object(wine_commands.proton, "is_proton_path", return_value=True),
            patch.object(wine_commands.proton, "update_proton_env"),
            patch.object(wine_commands.proton, "get_umu_path", return_value="umu-run"),
        ):
            self.assertEqual(self.run_setup(), ["firejail", "--net=none", "umu-run", SETUP])

    def test_registry_changes_do_not_get_the_prefix(self):
        # A sandbox could hide the temporary .reg file, and the change would be lost silently
        wine_commands.set_regedit_file("/cache/keys.reg", wine_path=WINE, prefix="/prefix", arch="win32")
        wine_commands.delete_registry_key("HKEY_CURRENT_USER\\Test", wine_path=WINE, prefix="/prefix", arch="win32")
        self.assertEqual([command[0] for command in self.commands], [WINE, WINE])

    def test_registry_changes_wait_for_wineserver_only_with_a_prefix(self):
        # Without a stderr file, stderr is a pipe that stays open until wineserver exits. Otherwise
        # a sandboxed setup program could use the services that regedit started outside the sandbox.
        for prefix_command, waits in (("firejail", True), ("", False)):
            with self.subTest(prefix_command=prefix_command):
                self.runner.system_config = get_config(prefix_command)
                wine_commands.set_regedit_file("/cache/keys.reg", wine_path=WINE, prefix="/prefix", arch="win32")
                self.assertEqual(self.stderr_files[-1] is None, waits)

    def test_blocking_setup_program_does_not_wait_for_wineserver(self):
        # What it leaves behind is sandboxed as well
        self.run_setup(blocking=True)
        self.assertIsNotNone(self.stderr_files[-1])
