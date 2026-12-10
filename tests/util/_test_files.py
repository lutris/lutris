import os
from unittest import TestCase

from lutris.util.files import get_display_path


class TestGetDisplayPath(TestCase):
    def test_collapses_home_directory(self):
        home = os.path.expanduser("~")
        self.assertEqual(get_display_path(home), "~")
        self.assertEqual(get_display_path(os.path.join(home, "Games", "test")), "~/Games/test")

    def test_leaves_other_paths_alone(self):
        home = os.path.expanduser("~")
        self.assertEqual(get_display_path("/opt/games"), "/opt/games")
        # A sibling directory that merely starts with the same name is not in home
        self.assertEqual(get_display_path(home + "-other/file"), home + "-other/file")
