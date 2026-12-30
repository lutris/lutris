import os
import tempfile
from unittest import TestCase

from lutris.util.files import (
    FileChange,
    compare_file_lists,
    get_display_path,
    get_file_list,
    read_file_list,
    write_file_list,
)

SECTION = "install"
FILE_LIST_NAME = "files.json"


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


class TestFileLists(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.folder = temp_dir.name
        self.write_file("bin/emulator", "build")
        self.write_file("data/games.xml", "build")
        self.file_list_path = os.path.join(self.folder, FILE_LIST_NAME)

    def write_file(self, name, content, modified=1000):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as written_file:
            written_file.write(content)
        os.utime(path, (modified, modified))
        return path

    def get_changes(self, reference):
        return compare_file_lists(reference, get_file_list(self.folder, (FILE_LIST_NAME,)))

    def test_files_are_listed_by_name_size_and_modification_time(self):
        self.assertEqual(
            get_file_list(self.folder),
            [
                {"file": "bin/emulator", "size": 5, "modified": 1000},
                {"file": "data/games.xml", "size": 5, "modified": 1000},
            ],
        )

    def test_single_file_is_listed_by_its_name(self):
        path = os.path.join(self.folder, "bin/emulator")
        self.assertEqual(get_file_list(path), [{"file": "emulator", "size": 5, "modified": 1000}])

    def test_changes_since_the_list_was_written_are_found(self):
        write_file_list(self.file_list_path, SECTION, self.folder, (FILE_LIST_NAME,))
        reference = read_file_list(self.file_list_path, SECTION)
        self.assertEqual(
            self.get_changes(reference), {FileChange.ADDED: [], FileChange.MODIFIED: [], FileChange.REMOVED: []}
        )

        self.write_file("saves/slot1.sav", "user")
        self.write_file("data/games.xml", "edited")
        os.remove(os.path.join(self.folder, "bin/emulator"))

        self.assertEqual(
            self.get_changes(reference),
            {
                FileChange.ADDED: ["saves/slot1.sav"],
                FileChange.MODIFIED: ["data/games.xml"],
                FileChange.REMOVED: ["bin/emulator"],
            },
        )

    def test_same_size_with_another_modification_time_is_a_change(self):
        reference = get_file_list(self.folder)
        self.write_file("data/games.xml", "other", modified=2000)
        self.assertEqual(self.get_changes(reference)[FileChange.MODIFIED], ["data/games.xml"])

    def test_lists_without_modification_times_are_compared_by_size(self):
        """The file lists made where runners are built only have sizes."""
        reference = [{"file": "bin/emulator", "size": 5}, {"file": "data/games.xml", "size": 5}]
        self.assertEqual(self.get_changes(reference)[FileChange.MODIFIED], [])
        self.write_file("data/games.xml", "edited", modified=2000)
        self.write_file("bin/emulator", "other", modified=2000)
        self.assertEqual(self.get_changes(reference)[FileChange.MODIFIED], ["data/games.xml"])

    def test_missing_or_broken_file_list_is_not_usable(self):
        self.assertIsNone(read_file_list(self.file_list_path, SECTION))
        for content in ("{}", "not json"):
            self.write_file(FILE_LIST_NAME, content)
            self.assertIsNone(read_file_list(self.file_list_path, SECTION))
