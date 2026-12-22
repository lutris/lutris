"""Tests for the file and command helpers in lutris.util.system."""

import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from lutris.util import display, system
from lutris.util.system import merge_folders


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
            self.assertFalse(display._check_compositor_active({"check": ["check"]}))
            self.assertFalse(display._check_compositor_active({"check": ["check"], "active_result": b"true\n"}))
