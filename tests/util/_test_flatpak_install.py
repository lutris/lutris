import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lutris.installer.commands import CommandsMixin
from lutris.util.flatpak_install import stage_bundle, uninstall_user


class TestFlatpakBundleStaging(unittest.TestCase):
    def test_native_install_uses_original_path(self):
        bundle = Path("/tmp/game.flatpak")
        with patch("lutris.util.flatpak.is_sandboxed", return_value=False):
            self.assertEqual(stage_bundle(bundle), (bundle, ""))

    def test_sandboxed_install_reuses_bundle_in_app_cache(self):
        with tempfile.TemporaryDirectory() as home:
            bundle = Path(home) / ".var/app/net.lutris.Lutris/cache/lutris/game.flatpak"
            bundle.parent.mkdir(parents=True)
            bundle.write_bytes(b"bundle")
            with (
                patch("lutris.util.flatpak.is_sandboxed", return_value=True),
                patch("lutris.util.flatpak_install.Path.home", return_value=Path(home)),
                patch.dict("os.environ", {"FLATPAK_ID": "net.lutris.Lutris"}),
            ):
                self.assertEqual(stage_bundle(bundle), (bundle.resolve(), ""))
            self.assertEqual(list(bundle.parent.iterdir()), [bundle])

    def test_sandboxed_install_stages_bundle_in_shared_cache(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as source:
            bundle = Path(source) / "engine.flatpak"
            bundle.write_bytes(b"bundle")
            with (
                patch("lutris.util.flatpak.is_sandboxed", return_value=True),
                patch("lutris.util.flatpak_install.Path.home", return_value=Path(home)),
                patch.dict("os.environ", {"FLATPAK_ID": "net.lutris.Lutris"}),
            ):
                staged, directory = stage_bundle(bundle)
            self.assertEqual(staged.read_bytes(), b"bundle")
            self.assertIn(".var/app/net.lutris.Lutris/cache/lutris/flatpak-install", str(staged))
            self.assertTrue(directory)


class TestFlatpakCommands(unittest.TestCase):
    def test_installer_tasks(self):
        for options, expected in (
            ({}, ["flathub", "org.example.Game"]),
            ({"file": "package"}, ["--bundle", "/tmp/example.flatpak"]),
            ({"appid": "org.example.Other"}, ["flathub", "org.example.Other"]),
        ):
            with self.subTest(options=options):
                interpreter = CommandsMixin()
                interpreter.installer = SimpleNamespace(
                    runner="flatpak", script={"game": {"appid": "org.example.Game"}}
                )
                interpreter.interpreter_ui_delegate = Mock()
                interpreter._substitute = lambda value: "/tmp/example.flatpak" if value == "package" else value
                with (
                    patch("lutris.util.flatpak.get_command", return_value=["flatpak"]),
                    patch("lutris.util.flatpak.is_sandboxed", return_value=False),
                    patch(
                        "lutris.monitored_command.MonitoredCommand.start",
                        lambda cmd: setattr(cmd, "game_process", Mock()),
                    ),
                    patch("lutris.installer.commands.schedule_repeating_at_idle"),
                ):
                    self.assertEqual(interpreter.task({"name": "install_flatpak", **options}), "STOP")
                command = interpreter.interpreter_ui_delegate.attach_log.call_args.args[0]
                self.assertEqual(command.command, ["flatpak", "install", "--user", "--noninteractive", *expected])

                game = interpreter.installer.script["game"]
                self.assertNotIn("install_type", game)
                command.return_code = "0"
                command.is_running = False
                interpreter._iter_commands = Mock()
                interpreter._monitor_task(command)
                self.assertEqual(game.get("install_type"), None if "appid" in options else "user")

    def test_uninstall_ref(self):
        for arch, branch, expected in (
            ("", "", ["--", "org.example.Game"]),
            ("", "stable", ["--", "org.example.Game//stable"]),
            ("x86_64", "beta", ["--", "org.example.Game/x86_64/beta"]),
            ("x86_64", "", ["--arch=x86_64", "--", "org.example.Game"]),
        ):
            with (
                self.subTest(arch=arch, branch=branch),
                patch("lutris.util.flatpak.get_command", return_value=["flatpak"]),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                uninstall_user("org.example.Game", arch, branch)
                self.assertEqual(
                    run.call_args.args[0], ["flatpak", "uninstall", "--user", "--noninteractive", *expected]
                )


if __name__ == "__main__":
    unittest.main()
