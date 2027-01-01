"""Tests for how runners locate a launch config's 'exe', and which directory a relative
one is found in."""

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.runners import linux as linux_module
from lutris.runners import wine as wine_module
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class LaunchConfigExeTestCase(TestCase):
    """Provides a game directory, with a 'Tools' directory in it that a launch config
    can use as its working directory. Each holds an executable, and 'Both.exe' is in both."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.game_dir = os.path.join(temp_dir.name, "game")
        self.config_dir = os.path.join(self.game_dir, "Tools")
        os.makedirs(self.config_dir)
        for path in [
            os.path.join(self.game_dir, "Game.exe"),
            os.path.join(self.game_dir, "Both.exe"),
            os.path.join(self.config_dir, "Tool.exe"),
            os.path.join(self.config_dir, "Both.exe"),
        ]:
            with open(path, "w", encoding="utf-8"):
                pass

    def call(self, method_name, launch_config):
        raise NotImplementedError

    def get_exe(self, launch_config):
        return self.call("get_launch_config_exe", launch_config)

    def get_exe_dir(self, launch_config):
        return self.call("get_launch_config_exe_dir", launch_config)

    def get_launched_file(self, launch_config):
        """Returns the absolute path of the exe the game would run, which is relative
        to the directory it runs in if it isn't absolute already."""
        exe = self.get_exe(launch_config)
        run_dir = self.call("get_launch_config_working_dir", launch_config) or self.game_dir
        return os.path.normpath(os.path.join(run_dir, exe))

    def assert_saving_keeps_the_exe(self, launch_config):
        """The launch config UI shows a relative exe joined to get_launch_config_exe_dir(),
        and saves that if it's edited; the game must still run the same file."""
        launched_file = self.get_launched_file(launch_config)
        self.assertTrue(os.path.isfile(launched_file), launched_file)

        saved_exe = os.path.join(self.get_exe_dir(launch_config), launch_config["exe"])
        self.assertEqual(self.get_launched_file(dict(launch_config, exe=saved_exe)), launched_file)


class TestRunnerLaunchConfigExe(LaunchConfigExeTestCase):
    """The base Runner leaves a relative exe relative to the directory the game runs in."""

    def call(self, method_name, launch_config):
        runner = linux_module.linux()
        with patch.object(linux_module.linux, "working_dir", self.game_dir):
            return getattr(runner, method_name)(launch_config)

    def test_missing_exe_is_empty(self):
        self.assertEqual(self.get_exe({}), "")
        self.assertEqual(self.get_exe({"exe": None}), "")

    def test_absolute_exe_is_unchanged(self):
        exe = os.path.join(self.game_dir, "game.exe")  # wrong case, but this runner doesn't correct it
        self.assertEqual(self.get_exe({"exe": exe}), exe)

    def test_home_is_expanded(self):
        self.assertEqual(self.get_exe({"exe": "~/Game.exe"}), os.path.expanduser("~/Game.exe"))

    def test_relative_exe_stays_relative(self):
        self.assertEqual(self.get_exe({"exe": "Game.exe"}), "Game.exe")
        self.assertEqual(self.get_exe({"exe": "Tool.exe", "working_dir": self.config_dir}), "Tool.exe")

    def test_exe_relative_to_the_game_is_made_relative_to_the_config(self):
        launch_config = {"exe": "Tools/Tool.exe", "working_dir": self.config_dir}
        self.assertEqual(self.get_exe(launch_config), "Tool.exe")

    def test_gog_style_exe_relative_to_the_game_with_a_relative_working_dir(self):
        # Like GOG's F.E.A.R. expansions (#4662): both paths are relative to the game
        launch_config = {"exe": "Tools/Tool.exe", "working_dir": "Tools"}
        self.assertEqual(self.get_exe(launch_config), "Tool.exe")
        self.assertEqual(self.get_launched_file(launch_config), os.path.join(self.config_dir, "Tool.exe"))
        self.assert_saving_keeps_the_exe(launch_config)

    def test_exe_dir_is_the_config_working_dir(self):
        self.assertEqual(self.get_exe_dir({"exe": "Tool.exe", "working_dir": self.config_dir}), self.config_dir)

    def test_exe_dir_resolves_a_relative_config_working_dir_against_the_game(self):
        self.assertEqual(self.get_exe_dir({"exe": "Tool.exe", "working_dir": "Tools"}), self.config_dir)

    def test_exe_dir_is_the_game_working_dir_without_a_config_working_dir(self):
        self.assertEqual(self.get_exe_dir({"exe": "Game.exe"}), self.game_dir)

    def test_exe_dir_is_the_game_working_dir_if_the_config_working_dir_is_missing(self):
        self.assertEqual(self.get_exe_dir({"exe": "Game.exe", "working_dir": "Missing"}), self.game_dir)

    def test_exe_dir_is_the_game_working_dir_if_the_exe_is_relative_to_the_game(self):
        self.assertEqual(self.get_exe_dir({"exe": "Tools/Tool.exe", "working_dir": self.config_dir}), self.game_dir)

    def test_saving_keeps_the_exe(self):
        for launch_config in [
            {"exe": "Game.exe"},
            {"exe": "Tools/Tool.exe"},
            {"exe": "Tool.exe", "working_dir": self.config_dir},
            {"exe": "Tool.exe", "working_dir": "Tools"},
            {"exe": "Both.exe", "working_dir": self.config_dir},
            {"exe": "Tools/Tool.exe", "working_dir": self.config_dir},
            {"exe": "Tools/Tool.exe", "working_dir": "Tools"},
            {"exe": "Game.exe", "working_dir": "Missing"},
        ]:
            with self.subTest(launch_config=launch_config):
                self.assert_saving_keeps_the_exe(launch_config)


class TestWineLaunchConfigExe(LaunchConfigExeTestCase):
    """Wine resolves a relative exe against the game_path, if it has one, and corrects
    Windows-style paths."""

    game_path = ""

    def setUp(self):
        super().setUp()
        self.game_path = self.game_dir

    def call(self, method_name, launch_config):
        runner = wine_module.wine(wine_arch="win64")
        with (
            patch.object(wine_module.wine, "game_path", self.game_path),
            patch.object(wine_module.wine, "working_dir", self.game_dir),
        ):
            return getattr(runner, method_name)(launch_config)

    def test_missing_exe_is_empty(self):
        self.assertEqual(self.get_exe({}), "")

    def test_relative_exe_is_resolved_against_the_game_path(self):
        # A config working directory does not change this
        launch_config = {"exe": "Tools/Tool.exe", "working_dir": self.config_dir}
        self.assertEqual(self.get_exe(launch_config), os.path.join(self.config_dir, "Tool.exe"))

    def test_relative_exe_prefers_the_game_path_when_found_in_both(self):
        launch_config = {"exe": "Both.exe", "working_dir": self.config_dir}
        self.assertEqual(self.get_exe(launch_config), os.path.join(self.game_dir, "Both.exe"))

    def test_relative_exe_found_only_in_the_config_working_dir_is_resolved_there(self):
        launch_config = {"exe": "Tool.exe", "working_dir": self.config_dir}
        self.assertEqual(self.get_exe(launch_config), os.path.join(self.config_dir, "Tool.exe"))

    def test_gog_style_exe_relative_to_the_game_working_dir(self):
        # Like GOG's F.E.A.R. expansions (#4662): both paths are relative to the game's
        # working directory, which is inside the game_path (the prefix), with a backslash.
        self.game_path = os.path.dirname(self.game_dir)
        launch_config = {"exe": "Tools\\Tool.exe", "working_dir": "Tools"}
        self.assertEqual(self.get_exe(launch_config), os.path.join(self.config_dir, "Tool.exe"))
        self.assertEqual(self.get_exe_dir(launch_config), self.game_dir)
        self.assert_saving_keeps_the_exe(launch_config)

    def test_relative_exe_has_its_case_corrected(self):
        self.assertEqual(self.get_exe({"exe": "tools/tool.exe"}), os.path.join(self.config_dir, "Tool.exe"))

    def test_absolute_exe_has_its_case_corrected_without_a_game_path(self):
        self.game_path = ""
        exe = os.path.join(self.config_dir, "tool.exe")
        self.assertEqual(self.get_exe({"exe": exe}), os.path.join(self.config_dir, "Tool.exe"))

    def test_backslashes_are_corrected(self):
        self.assertEqual(self.get_exe({"exe": "Tools\\Tool.exe"}), os.path.join(self.config_dir, "Tool.exe"))

    def test_relative_exe_stays_relative_without_a_game_path(self):
        self.game_path = ""
        self.assertEqual(self.get_exe({"exe": "Tool.exe", "working_dir": self.config_dir}), "Tool.exe")

    def test_exe_dir_is_the_game_path_even_with_a_config_working_dir(self):
        launch_config = {"exe": "Tools/Tool.exe", "working_dir": self.config_dir}
        self.assertEqual(self.get_exe_dir(launch_config), self.game_dir)

    def test_exe_dir_is_the_config_working_dir_if_the_exe_is_found_only_there(self):
        self.assertEqual(self.get_exe_dir({"exe": "Tool.exe", "working_dir": self.config_dir}), self.config_dir)

    def test_exe_dir_is_the_config_working_dir_without_a_game_path(self):
        self.game_path = ""
        self.assertEqual(self.get_exe_dir({"exe": "Tool.exe", "working_dir": self.config_dir}), self.config_dir)

    def test_exe_dir_is_the_game_working_dir_without_a_game_path_or_config_working_dir(self):
        self.game_path = ""
        self.assertEqual(self.get_exe_dir({"exe": "Game.exe"}), self.game_dir)

    def test_saving_keeps_the_exe(self):
        for launch_config in [
            {"exe": "Game.exe"},
            {"exe": "tools/tool.exe"},
            {"exe": "Tools\\Tool.exe"},
            {"exe": "Tools\\Tool.exe", "working_dir": self.config_dir},
            {"exe": "Tool.exe", "working_dir": self.config_dir},
            {"exe": "Both.exe", "working_dir": self.config_dir},
        ]:
            with self.subTest(launch_config=launch_config):
                self.assert_saving_keeps_the_exe(launch_config)

    def test_saving_keeps_the_exe_with_a_game_path_outside_the_working_dir(self):
        # The game_path is usually the prefix, with the game's working dir inside it
        self.game_path = os.path.dirname(self.game_dir)
        for launch_config in [
            {"exe": "game/Game.exe"},
            {"exe": "Game.exe", "working_dir": self.config_dir},
            {"exe": "Tool.exe", "working_dir": self.config_dir},
            {"exe": "Tools\\Tool.exe", "working_dir": "Tools"},
        ]:
            with self.subTest(launch_config=launch_config):
                self.assert_saving_keeps_the_exe(launch_config)

    def test_saving_keeps_the_exe_without_a_game_path(self):
        # Without a game_path, a relative exe is left relative, so nothing corrects
        # its case or backslashes; those can't run, and are not tested here.
        self.game_path = ""
        for launch_config in [
            {"exe": "Game.exe"},
            {"exe": "Tools/Tool.exe"},
            {"exe": "Tool.exe", "working_dir": self.config_dir},
            {"exe": "Both.exe", "working_dir": self.config_dir},
            {"exe": "Tools/Tool.exe", "working_dir": self.config_dir},
        ]:
            with self.subTest(launch_config=launch_config):
                self.assert_saving_keeps_the_exe(launch_config)
