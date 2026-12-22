"""Tests for keeping the computer awake while downloads or games are running."""

import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from gi.repository import Gtk

from lutris.util.display import DBusScreenSaverInhibitor
from lutris.util.downloader import SimpleDownloader
from lutris.util.suspend_inhibitor import SuspendInhibitor


class SuspendInhibitorTestCase(TestCase):
    def setUp(self):
        self.app = MagicMock(spec=Gtk.Application, window=None)
        self.app.inhibit.return_value = 42
        self.idle_tasks = []
        for patcher in (
            patch("lutris.util.suspend_inhibitor.Gio.Application.get_default", side_effect=lambda: self.app),
            patch("lutris.util.suspend_inhibitor.schedule_at_idle", side_effect=self.idle_tasks.append),
            patch.multiple(
                SuspendInhibitor, _active=[], _app=None, _cookie=0, _requested_flags=Gtk.ApplicationInhibitFlags(0)
            ),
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

    def test_can_keep_the_screen_on(self):
        with SuspendInhibitor("Testing", keep_screen_on=True).inhibit():
            self.run_idle_tasks()
        _window, flags, _reason = self.app.inhibit.call_args.args
        self.assertEqual(flags, Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE)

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


class TestGameDuringDownload(SuspendInhibitorTestCase):
    """KDE drops a second inhibition, so there must never be two at the same time"""

    SUSPEND = Gtk.ApplicationInhibitFlags.SUSPEND
    SUSPEND_AND_IDLE = Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE

    def setUp(self):
        super().setUp()
        self.held = {}
        self.app.inhibit.side_effect = self.hold
        self.app.uninhibit.side_effect = self.held.pop
        self.download = SuspendInhibitor("Downloading files")
        self.games = DBusScreenSaverInhibitor()

    def hold(self, _window, flags, reason):
        self.assertFalse(self.held)
        cookie = self.app.inhibit.call_count
        self.held[cookie] = (flags, reason)
        return cookie

    def assert_held(self, *expected):
        self.run_idle_tasks()
        self.assertEqual(list(self.held.values()), list(expected))

    def test_game_started_during_a_download_keeps_the_screen_on(self):
        with self.download.inhibit():
            self.assert_held((self.SUSPEND, "Downloading files"))
            cookie = self.games.inhibit("Test Game")
            self.assert_held((self.SUSPEND_AND_IDLE, "Downloading files, Running game: Test Game"))
        # Not replaced when the download is done, as the screen could turn off meanwhile
        self.assert_held((self.SUSPEND_AND_IDLE, "Downloading files, Running game: Test Game"))
        self.games.uninhibit(cookie)
        self.assert_held()

    def test_download_continues_after_the_game(self):
        cookie = self.games.inhibit("Test Game")
        self.assert_held((self.SUSPEND_AND_IDLE, "Running game: Test Game"))
        with self.download.inhibit():
            self.assert_held((self.SUSPEND_AND_IDLE, "Running game: Test Game"))
            self.games.uninhibit(cookie)
            self.assert_held((self.SUSPEND, "Downloading files"))
        self.assert_held()


class TestScreenSaverInhibitor(SuspendInhibitorTestCase):
    """Games use D-Bus on some desktops, and a SuspendInhibitor otherwise"""

    def setUp(self):
        super().setUp()
        self.inhibitor = DBusScreenSaverInhibitor()

    def test_uses_dbus_if_available(self):
        self.inhibitor.proxy = MagicMock()
        self.inhibitor.proxy.Inhibit.return_value = 7
        self.inhibitor.uninhibit(self.inhibitor.inhibit("Test Game"))
        self.run_idle_tasks()

        self.inhibitor.proxy.UnInhibit.assert_called_once_with("(u)", 7)
        self.app.inhibit.assert_not_called()

    def test_falls_back_to_gtk_and_keeps_the_screen_on(self):
        proxies = {
            "no interface": None,
            "no cookie": MagicMock(**{"Inhibit.return_value": 0}),
            "error": MagicMock(**{"Inhibit.side_effect": ValueError()}),
        }
        for name, proxy in proxies.items():
            with self.subTest(name):
                self.app.reset_mock()
                self.inhibitor.proxy = proxy
                cookie = self.inhibitor.inhibit("Test Game")
                self.run_idle_tasks()
                _window, flags, reason = self.app.inhibit.call_args.args
                self.assertEqual(flags, Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE)
                self.assertEqual(reason, "Running game: Test Game")
                self.app.uninhibit.assert_not_called()

                self.inhibitor.uninhibit(cookie)
                self.run_idle_tasks()
                self.app.uninhibit.assert_called_once_with(42)

    def test_each_game_is_released_the_way_it_was_inhibited(self):
        self.inhibitor.proxy = MagicMock(**{"Inhibit.side_effect": [7, 0]})
        dbus_cookie = self.inhibitor.inhibit("First Game")
        gtk_cookie = self.inhibitor.inhibit("Second Game")
        self.run_idle_tasks()

        self.inhibitor.uninhibit(dbus_cookie)
        self.run_idle_tasks()
        self.inhibitor.proxy.UnInhibit.assert_called_once_with("(u)", 7)
        self.app.uninhibit.assert_not_called()

        self.inhibitor.uninhibit(gtk_cookie)
        self.run_idle_tasks()
        self.app.uninhibit.assert_called_once_with(42)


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
