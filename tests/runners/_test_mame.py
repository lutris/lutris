import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from lutris.runners import mame as mame_module
from lutris.runners.mame import mame
from lutris.util.test_config import setup_test_environment

setup_test_environment()

SYSTEMS = {"a2600": {"manufacturer": "Atari", "description": "Atari 2600 (NTSC)", "year": "1977"}}


class TestMachinePlatform(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.systems_path = os.path.join(temp_dir.name, "systems.json")
        for patcher in (
            patch.object(mame, "SYSTEMS_PATH", self.systems_path),
            patch.object(mame_module, "get_supported_systems", return_value=SYSTEMS),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        mame_module._get_machine_mapping.cache_clear()
        self.addCleanup(mame_module._get_machine_mapping.cache_clear)

    def get_platform(self, machine):
        runner = mame()
        runner.config = MagicMock()
        runner.config.game_config = {"machine": machine}
        return runner.get_platform()

    def test_platform_found_after_systems_cache_is_built(self):
        """A lookup made before the systems cache exists must not hide it once it is built."""
        with patch("lutris.util.jobs.AsyncCall") as async_call:
            self.assertEqual(self.get_platform("a2600"), "")
        # The background build finishes: systems.json now exists, and the completion callback fires.
        with open(self.systems_path, "w", encoding="utf-8") as systems_file:
            systems_file.write("{}")
        on_loaded = async_call.call_args.args[1]
        on_loaded(True, None)
        self.assertEqual(self.get_platform("a2600"), "Atari 2600 (NTSC)")


class TestConfigDir(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.legacy_dir = os.path.join(temp_dir.name, ".mame")
        self.runner_dir = os.path.join(temp_dir.name, "runners", "mame")
        os.makedirs(self.runner_dir)
        for patcher in (
            patch.object(mame_module, "LEGACY_CONFIG_DIR", self.legacy_dir),
            patch.object(mame_module, "MAME_RUNNER_DIR", self.runner_dir),
            patch.object(mame, "get_command", return_value=["mame"]),
            patch.object(mame_module.runtime, "get_env", return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def prelaunch(self):
        with patch.object(mame_module.system, "execute") as execute:
            mame().prelaunch()
        return execute

    def play_command(self):
        runner = mame()
        runner.config = MagicMock()
        runner.config.game_config = {"main_file": "/roms/pacman.zip"}
        runner.config.runner_config = {}
        return runner.play()["command"]

    def test_new_config_goes_to_runner_dir(self):
        """Without settings in ~/.mame, the config is created in the runner folder and ~/.mame is left alone."""
        execute = self.prelaunch()
        self.assertFalse(os.path.exists(self.legacy_dir))
        execute.assert_called_once()
        self.assertEqual(execute.call_args.kwargs["cwd"], self.runner_dir)
        self.assertEqual(mame().config_dir, self.runner_dir)

    def test_launch_reads_config_from_where_it_was_created(self):
        command = self.play_command()
        self.assertEqual(command[command.index("-inipath") + 1], self.runner_dir)

    def test_existing_config_is_not_recreated(self):
        """The mame.ini written by -createconfig is found on the next launch."""
        with open(os.path.join(self.runner_dir, "mame.ini"), "w", encoding="utf-8") as ini_file:
            ini_file.write("")
        self.prelaunch().assert_not_called()

    def test_settings_in_legacy_dir_are_kept(self):
        os.makedirs(self.legacy_dir)
        with open(os.path.join(self.legacy_dir, "ui.ini"), "w", encoding="utf-8") as ini_file:
            ini_file.write("")
        self.assertEqual(mame().config_dir, self.legacy_dir)
        execute = self.prelaunch()
        self.assertEqual(execute.call_args.kwargs["cwd"], self.legacy_dir)
        command = self.play_command()
        self.assertEqual(command[command.index("-inipath") + 1], self.legacy_dir)

    def test_runner_config_is_kept_when_legacy_dir_gains_ini_files(self):
        """Ini files appearing in ~/.mame later (e.g. a MAME run by hand) don't move the config back."""
        with open(os.path.join(self.runner_dir, "mame.ini"), "w", encoding="utf-8") as ini_file:
            ini_file.write("")
        os.makedirs(self.legacy_dir)
        with open(os.path.join(self.legacy_dir, "mame.ini"), "w", encoding="utf-8") as ini_file:
            ini_file.write("")
        self.assertEqual(mame().config_dir, self.runner_dir)
        self.prelaunch().assert_not_called()
        command = self.play_command()
        self.assertEqual(command[command.index("-inipath") + 1], self.runner_dir)

    def test_empty_legacy_dir_is_ignored(self):
        os.makedirs(self.legacy_dir)
        self.assertEqual(mame().config_dir, self.runner_dir)

    def test_legacy_dir_without_runner_dir(self):
        """A MAME that isn't Lutris's own build (e.g. the Flatpak) keeps using ~/.mame."""
        os.rmdir(self.runner_dir)
        self.assertEqual(mame().config_dir, self.legacy_dir)
        execute = self.prelaunch()
        self.assertTrue(os.path.isdir(self.legacy_dir))
        self.assertEqual(execute.call_args.kwargs["cwd"], self.legacy_dir)
