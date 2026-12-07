import os
from unittest import TestCase
from unittest.mock import patch

from lutris.runners.flatpak import flatpak
from lutris.util.flatpak import is_flatpak_owned_path
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestFlatpakRemoveGameData(TestCase):
    def remove(self, game_path):
        runner = flatpak()
        with (
            patch("lutris.runners.runner.system.remove_folder") as remove_folder,
            patch("lutris.monitored_command.MonitoredCommand.start") as start,
        ):
            runner.remove_game_data(app_id="org.example.Game", game_path=game_path)
        start.assert_not_called()
        return remove_folder

    def test_delete_files_trashes_game_directory(self):
        """'Delete Files' must trash the game's directory, not uninstall the Flatpak app."""
        self.remove("/games/example").assert_called_once_with("/games/example")

    def test_never_deletes_flatpak_directories(self):
        for path in (
            "~/.var/app/org.example.Game",
            "~/.local/share/flatpak/app/org.example.Game",
            "/var/lib/flatpak/app/org.example.Game",
        ):
            with self.subTest(path=path):
                self.remove(os.path.expanduser(path)).assert_not_called()


class TestIsFlatpakOwnedPath(TestCase):
    def test_flatpak_roots_and_contents(self):
        self.assertTrue(is_flatpak_owned_path("~/.var/app"))
        self.assertTrue(is_flatpak_owned_path("~/.var/app/org.example.Game/data"))
        self.assertTrue(is_flatpak_owned_path("/var/lib/flatpak"))

    def test_lookalike_and_unrelated_paths(self):
        self.assertFalse(is_flatpak_owned_path("~/.var/application"))
        self.assertFalse(is_flatpak_owned_path("/var/lib/flatpak-games/foo"))
        self.assertFalse(is_flatpak_owned_path("~/Games/example"))
