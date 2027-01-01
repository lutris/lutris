"""Tests for the file and command helpers in lutris.util.system."""

import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from lutris.util import display, system
from lutris.util.system import merge_folders, move_without_overwriting


class TestMergeFolders(unittest.TestCase):
    """Games often ship links, like 'lib -> lib64'; a merge must keep them as links."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.source = os.path.join(temp_dir.name, "source")
        self.destination = os.path.join(temp_dir.name, "destination")
        os.makedirs(os.path.join(self.source, "lib64"))
        os.makedirs(self.destination)
        with open(os.path.join(self.source, "lib64", "libgame.so"), "w", encoding="utf-8") as library:
            library.write("library")
        with open(os.path.join(self.source, "start.sh"), "w", encoding="utf-8") as script:
            script.write("#!/bin/sh")
        os.symlink("lib64", os.path.join(self.source, "lib"))
        os.symlink("start.sh", os.path.join(self.source, "launch.sh"))

    def merged(self, name):
        return os.path.join(self.destination, name)

    def test_link_to_a_folder_stays_a_link(self):
        merge_folders(self.source, self.destination)
        self.assertTrue(os.path.islink(self.merged("lib")))
        self.assertEqual(os.readlink(self.merged("lib")), "lib64")
        self.assertTrue(os.path.isfile(self.merged("lib/libgame.so")))

    def test_link_to_a_file_stays_a_link(self):
        merge_folders(self.source, self.destination)
        self.assertEqual(os.readlink(self.merged("launch.sh")), "start.sh")

    def test_folder_already_in_the_destination_is_kept(self):
        os.makedirs(self.merged("lib"))
        merge_folders(self.source, self.destination)
        self.assertFalse(os.path.islink(self.merged("lib")))


class TestCommandTimeouts(unittest.TestCase):
    """Helper programs can freeze, for instance on a broken graphics driver; Lutris must not freeze with them."""

    def assert_stopped_early(self, start_time):
        self.assertLess(time.monotonic() - start_time, 5)

    def test_execute_stops_the_command(self):
        start_time = time.monotonic()
        self.assertEqual(system.execute(["sleep", "10"], timeout=0.1), "")
        self.assert_stopped_early(start_time)

    def test_execute_with_error_stops_the_command(self):
        start_time = time.monotonic()
        self.assertEqual(system.execute_with_error(["sleep", "10"], timeout=0.1), ("", ""))
        self.assert_stopped_early(start_time)

    def test_execute_returns_output_within_the_timeout(self):
        self.assertEqual(system.execute(["echo", "hello"], timeout=5), "hello")

    def test_locale_list_falls_back_to_the_current_locale(self):
        error = subprocess.TimeoutExpired(["locale", "-a"], 5)
        with (
            patch.object(system.subprocess, "run", side_effect=error),
            patch.dict(os.environ, {"LANG": "de_DE.UTF-8"}),
        ):
            self.assertEqual(system.get_locale_list(), ["de_DE.UTF-8"])

    def test_unresponsive_compositor_is_not_active(self):
        error = subprocess.TimeoutExpired(["check"], 5)
        with patch.object(display.subprocess, "run", side_effect=error):
            for desktop_environment in (None, display.DesktopEnvironment.XFCE):
                with patch.object(display, "get_desktop_environment", return_value=desktop_environment):
                    self.assertFalse(display.is_compositing_enabled())


class TestMoveWithoutOverwriting(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.source = os.path.join(temp_dir.name, "source")
        self.destination = os.path.join(temp_dir.name, "parent", "destination")

    def write_file(self, folder, name, content):
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as written_file:
            written_file.write(content)

    def read_file(self, folder, name):
        with open(os.path.join(folder, name), encoding="utf-8") as read_file:
            return read_file.read()

    def test_folder_is_moved_to_a_new_destination(self):
        self.write_file(self.source, "saves/slot1.sav", "source")
        move_without_overwriting(self.source, self.destination)
        self.assertEqual(self.read_file(self.destination, "saves/slot1.sav"), "source")
        self.assertFalse(os.path.exists(self.source))

    def test_folders_are_merged_and_existing_files_are_kept(self):
        self.write_file(self.source, "saves/slot1.sav", "source")
        self.write_file(self.source, "saves/slot2.sav", "source")
        self.write_file(self.destination, "saves/slot1.sav", "destination")
        move_without_overwriting(self.source, self.destination)
        self.assertEqual(self.read_file(self.destination, "saves/slot1.sav"), "destination")
        self.assertEqual(self.read_file(self.destination, "saves/slot2.sav"), "source")
        self.assertEqual(self.read_file(self.source, "saves/slot1.sav"), "source")
        self.assertFalse(os.path.exists(os.path.join(self.source, "saves/slot2.sav")))
