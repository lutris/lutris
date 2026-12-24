"""Tests that the runner options are shown without waiting for the Wine versions
to be searched for on disk."""

import os
import threading
import time
from unittest import TestCase, skipIf
from unittest.mock import patch

from gi.repository import GLib, Gtk

from lutris.config import LutrisConfig
from lutris.gui.config.boxes import RunnerBox
from lutris.gui.widgets.common import KeyValueDropDown
from lutris.gui.widgets.utils import get_widget_children
from lutris.runners import wine as wine_runner
from lutris.util.test_config import setup_test_environment
from lutris.util.wine import proton

setup_test_environment()

RELOAD_TIMEOUT = 10
VERSION_OPTION = "version"
INSTALLED_VERSION = "lutris-7.2-2-x86_64"
NEW_VERSION = "lutris-8.0-x86_64"


def find_widgets(widget: Gtk.Widget, widget_type: type) -> list:
    found = [widget] if isinstance(widget, widget_type) else []
    for child in get_widget_children(widget):
        found += find_widgets(child, widget_type)
    return found


# Creation of the RunnerBox widget requires a DISPLAY to be available
# Otherwise the following Gtk exception is raised:
# (nose2:<pid>): Gtk-CRITICAL **: 22:37:19.304: _gtk_style_provider_private_get_settings:
# assertion 'GTK_IS_STYLE_PROVIDER_PRIVATE (provider)' failed
XDISPLAY_NOT_SET = not os.environ.get("DISPLAY", None)


@skipIf(XDISPLAY_NOT_SET, "Skipping RunnerBox test, The RunnerBox widgets requires a DISPLAY in order to be created.")
class TestRunnerBox(TestCase):
    def setUp(self):
        self.versions = [INSTALLED_VERSION]
        self.are_options_loaded = True
        self.reload_thread = None
        self.reload_allowed = threading.Event()
        self.reload_finished = threading.Event()
        self.addCleanup(self.reload_allowed.set)

        patchers = [
            patch.object(wine_runner, "get_installed_wine_versions", side_effect=lambda: list(self.versions)),
            patch.object(proton, "get_proton_versions", return_value={}),
            patch.object(wine_runner.wine, "are_options_loaded", property(lambda _runner: self.are_options_loaded)),
            patch.object(wine_runner.wine, "reload_options", lambda _runner: self.reload_options()),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.box = RunnerBox("runner", LutrisConfig(runner_slug="wine"))

    def reload_options(self) -> bool:
        """Stands in for the search for Wine versions, which is slow and finds a new one."""
        self.reload_thread = threading.current_thread()
        self.reload_allowed.wait(RELOAD_TIMEOUT)
        self.versions.append(NEW_VERSION)
        self.are_options_loaded = True
        self.reload_finished.set()
        return True

    def wait_for_reload(self):
        """Runs the main loop until the reload has completed, and its callback too."""
        self.reload_allowed.set()
        deadline = time.monotonic() + RELOAD_TIMEOUT
        context = GLib.MainContext.default()
        while not self.reload_finished.is_set() or context.pending():
            self.assertLess(time.monotonic(), deadline, "The options were never reloaded")
            context.iteration(False)

    def get_version_choices(self) -> list[str]:
        gen = self.box.get_widget_generator()
        dropdown = find_widgets(gen.wrappers[VERSION_OPTION], KeyValueDropDown)[0]
        return list(dropdown._ids)

    def test_loaded_options_are_shown_before_they_are_reloaded(self):
        self.box.generate_widgets()

        self.assertFalse(self.reload_finished.is_set())
        self.assertEqual(self.get_version_choices().count(INSTALLED_VERSION), 1)
        self.assertEqual(find_widgets(self.box, Gtk.Spinner), [])

    def test_reload_runs_off_the_main_thread_and_updates_choices(self):
        self.box.generate_widgets()
        self.wait_for_reload()

        self.assertIsNot(self.reload_thread, threading.main_thread())
        self.assertIn(NEW_VERSION, self.get_version_choices())

    def test_unloaded_options_wait_for_the_reload_behind_a_spinner(self):
        self.are_options_loaded = False
        self.box.generate_widgets()

        self.assertEqual(len(find_widgets(self.box, Gtk.Spinner)), 1)
        self.assertEqual(find_widgets(self.box, KeyValueDropDown), [])

        self.wait_for_reload()

        self.assertIsNot(self.reload_thread, threading.main_thread())
        self.assertEqual(find_widgets(self.box, Gtk.Spinner), [])
        self.assertEqual(self.get_version_choices().count(NEW_VERSION), 1)
