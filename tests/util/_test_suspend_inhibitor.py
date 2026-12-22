"""Tests for keeping the computer awake while downloads are running."""

import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from gi.repository import Gtk

from lutris.util.downloader import SimpleDownloader
from lutris.util.suspend_inhibitor import SuspendInhibitor


class SuspendInhibitorTestCase(TestCase):
    def setUp(self):
        self.app = MagicMock(spec=Gtk.Application)
        self.app.inhibit.return_value = 42
        self.idle_tasks = []
        for patcher in (
            patch("lutris.util.suspend_inhibitor.Gio.Application.get_default", side_effect=lambda: self.app),
            patch("lutris.util.suspend_inhibitor.schedule_at_idle", side_effect=self.idle_tasks.append),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_idle_tasks(self):
        while self.idle_tasks:
            self.idle_tasks.pop(0)()


class TestSuspendInhibitor(SuspendInhibitorTestCase):
    def setUp(self):
        super().setUp()
        self.inhibitor = SuspendInhibitor("Testing")

    def test_inhibits_suspend_but_not_idle(self):
        with self.inhibitor.inhibit():
            self.run_idle_tasks()
            _window, flags, reason = self.app.inhibit.call_args.args
            self.assertEqual(flags, Gtk.ApplicationInhibitFlags.SUSPEND)
            self.assertEqual(reason, "Testing")
            self.app.uninhibit.assert_not_called()
        self.run_idle_tasks()
        self.app.uninhibit.assert_called_once_with(42)

    def test_overlapping_uses_share_one_inhibition(self):
        with self.inhibitor.inhibit():
            with self.inhibitor.inhibit():
                self.run_idle_tasks()
            self.run_idle_tasks()
            self.app.inhibit.assert_called_once()
            self.app.uninhibit.assert_not_called()
        self.run_idle_tasks()
        self.app.uninhibit.assert_called_once_with(42)

    def test_released_after_an_error(self):
        with self.assertRaises(ValueError), self.inhibitor.inhibit():
            self.run_idle_tasks()
            raise ValueError()
        self.run_idle_tasks()
        self.app.uninhibit.assert_called_once_with(42)

    def test_finished_before_the_main_loop_runs(self):
        with self.inhibitor.inhibit():
            pass
        self.run_idle_tasks()
        self.app.inhibit.assert_not_called()
        self.app.uninhibit.assert_not_called()

    def test_can_be_used_again(self):
        for _ in range(2):
            with self.inhibitor.inhibit():
                self.run_idle_tasks()
            self.run_idle_tasks()
        self.assertEqual(self.app.inhibit.call_count, 2)
        self.assertEqual(self.app.uninhibit.call_count, 2)

    def test_unsupported_platform(self):
        self.app.inhibit.return_value = 0
        with self.inhibitor.inhibit():
            self.run_idle_tasks()
        self.run_idle_tasks()
        self.app.uninhibit.assert_not_called()

    def test_without_an_application(self):
        self.app = None
        with self.inhibitor.inhibit():
            self.run_idle_tasks()
        self.run_idle_tasks()


class TestDownloadInhibitsSuspend(SuspendInhibitorTestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = os.path.join(folder.name, "source.bin")
        self.dest = os.path.join(folder.name, "dest.bin")
        Path(self.source).write_bytes(b"data")

    def download(self, url):
        """Runs a download, and any idle tasks its thread schedules at the start and the end."""
        downloader = SimpleDownloader(url, self.dest)
        original = downloader.async_download

        def async_download():
            self.run_idle_tasks()
            self.app.inhibit.assert_called_once()
            self.app.uninhibit.assert_not_called()
            original()

        with patch.object(downloader, "async_download", async_download):
            downloader.start()
            downloader.thread.join(timeout=10)
        self.assertFalse(downloader.thread.is_alive())
        self.run_idle_tasks()
        return downloader

    def test_completed_download(self):
        downloader = self.download(Path(self.source).as_uri())
        self.assertEqual(downloader.state, downloader.COMPLETED)
        self.app.uninhibit.assert_called_once_with(42)

    def test_failed_download(self):
        with patch.object(SimpleDownloader, "RETRY_DELAY", 0):
            downloader = self.download(Path(self.source + ".missing").as_uri())
        self.assertEqual(downloader.state, downloader.ERROR)
        self.app.uninhibit.assert_called_once_with(42)
