import os
from unittest import TestCase

from lutris.runners.flatpak import flatpak


class TestFlatpakGamePath(TestCase):
    def runner(self, directory):
        runner = object.__new__(flatpak)
        runner.game_data = {"directory": directory}
        return runner

    def test_external_data_directory_is_used_for_path_cache(self):
        self.assertEqual(
            self.runner("/home/test/Games/Example Game").resolve_game_path(), "/home/test/Games/Example Game"
        )

    def test_user_directory_is_expanded(self):
        self.assertEqual(
            self.runner("~/Games/example").resolve_game_path(),
            os.path.expanduser("~/Games/example"),
        )

    def test_imported_app_does_not_invent_a_deployment_path(self):
        self.assertEqual(self.runner("").resolve_game_path(), "")
