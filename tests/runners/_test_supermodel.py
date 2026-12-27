import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from lutris import settings
from lutris.runners import supermodel as supermodel_module
from lutris.runners.supermodel import supermodel
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestSupermodelUserFiles(unittest.TestCase):
    """Supermodel keeps the user's files in its folders of the user's home, and nothing in
    the runner directory."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.home = temp_dir.name
        self.runner_dir = os.path.join(self.home, "runners")
        self.build_dir = os.path.join(self.runner_dir, "supermodel")
        self.config_dir = os.path.join(self.home, ".config", "supermodel")
        self.data_dir = os.path.join(self.home, ".local", "share", "supermodel")
        self.rom = self.write_file(self.home, "roms", "daytona2.zip")
        self.executable = self.write_file(self.build_dir, "supermodel")
        self.games_file = self.write_file(self.build_dir, "Config", "Games.xml")
        self.write_file(self.build_dir, "Config", "Music.xml", content="build")
        self.write_file(self.build_dir, "Assets", "p1crosshair.bmp", content="build")
        for patcher in (
            patch.object(settings, "RUNNER_DIR", self.runner_dir),
            patch.object(supermodel_module, "LEGACY_HOME_DIR", os.path.join(self.home, ".supermodel")),
            patch.object(supermodel_module, "CONFIG_HOME_DIR", os.path.join(self.home, ".config")),
            patch.object(supermodel_module, "DATA_HOME_DIR", os.path.join(self.home, ".local", "share")),
            patch.dict(os.environ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            os.environ.pop(variable, None)

    def write_file(self, *path_parts, content=""):
        path = os.path.join(*path_parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as written_file:
            written_file.write(content)
        return path

    def read_file(self, *path_parts):
        with open(os.path.join(*path_parts), encoding="utf-8") as read_file:
            return read_file.read()

    def get_runner(self):
        runner = supermodel()
        runner.config = MagicMock(game_config={"main_file": self.rom}, runner_config={}, system_config={})
        return runner

    def test_supermodel_runs_out_of_the_runner_dir(self):
        """With a Config folder in its working directory, Supermodel writes to that directory."""
        launch_info = self.get_runner().play()
        self.assertEqual(launch_info["working_dir"], self.data_dir)
        self.assertEqual(launch_info["command"][:2], [self.executable, "-game-xml-file=" + self.games_file])
        self.assertEqual(launch_info["command"][-1], self.rom)

    def test_game_definitions_of_a_versioned_build_are_used(self):
        os.remove(self.executable)
        version_dir = os.path.join(self.build_dir, "0.3a-x86_64")
        executable = self.write_file(version_dir, "supermodel")
        games_file = self.write_file(version_dir, "Config", "Games.xml")
        command = self.get_runner().play()["command"]
        self.assertEqual(command[:2], [executable, "-game-xml-file=" + games_file])

    def test_other_builds_use_their_own_game_definitions(self):
        custom_executable = self.write_file(self.home, "custom", "supermodel")
        runner = self.get_runner()
        runner.config.runner_config = {"runner_executable": custom_executable}
        self.assertEqual(runner.play()["command"][:1], [custom_executable])
        self.assertFalse(any(arg.startswith("-game-xml-file") for arg in runner.play()["command"]))

    def test_user_files_are_moved_out_of_the_runner_dir(self):
        """Older versions of Lutris ran Supermodel in the runner directory."""
        self.write_file(self.build_dir, "Config", "Supermodel.ini", content="legacy")
        self.write_file(self.build_dir, "NVRAM", "daytona2.nv", content="legacy")
        self.write_file(self.build_dir, "Saves", "daytona2.st0", content="legacy")

        self.get_runner().prelaunch()

        self.assertEqual(self.read_file(self.config_dir, "Config", "Supermodel.ini"), "legacy")
        self.assertEqual(self.read_file(self.data_dir, "NVRAM", "daytona2.nv"), "legacy")
        self.assertEqual(self.read_file(self.data_dir, "Saves", "daytona2.st0"), "legacy")
        self.assertEqual(sorted(os.listdir(self.build_dir)), ["Assets", "Config", "supermodel"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.build_dir, "Config"))), ["Games.xml", "Music.xml"])

    def test_build_files_supermodel_needs_in_the_home_are_copied(self):
        self.write_file(self.data_dir, "Assets", "p1crosshair.bmp", content="mine")
        self.write_file(self.build_dir, "Assets", "p2crosshair.bmp", content="build")

        self.get_runner().prelaunch()

        self.assertEqual(self.read_file(self.config_dir, "Config", "Music.xml"), "build")
        self.assertEqual(self.read_file(self.data_dir, "Assets", "p1crosshair.bmp"), "mine")
        self.assertEqual(self.read_file(self.data_dir, "Assets", "p2crosshair.bmp"), "build")
        self.assertTrue(os.path.isfile(os.path.join(self.build_dir, "Config", "Music.xml")))

    def test_existing_supermodel_home_is_used(self):
        legacy_home = os.path.join(self.home, ".supermodel")
        os.makedirs(legacy_home)
        self.write_file(self.build_dir, "NVRAM", "daytona2.nv", content="legacy")

        self.get_runner().prelaunch()

        self.assertEqual(self.read_file(legacy_home, "NVRAM", "daytona2.nv"), "legacy")
        self.assertEqual(self.read_file(legacy_home, "Config", "Music.xml"), "build")
        self.assertEqual(self.get_runner().play()["working_dir"], legacy_home)

    def test_xdg_folders_are_used_without_the_default_ones(self):
        os.environ["XDG_DATA_HOME"] = os.path.join(self.home, "xdg-data")
        self.assertEqual(supermodel_module.get_data_dir(), os.path.join(self.home, "xdg-data", "supermodel"))
        os.makedirs(self.data_dir)
        self.assertEqual(supermodel_module.get_data_dir(), self.data_dir)
