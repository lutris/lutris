"""Tests for how installers are presented in the install dialog."""

import os
from unittest import TestCase, skipIf

from gi.repository import Gtk

from lutris.gui.installer.script_box import InstallerScriptBox
from lutris.gui.widgets.utils import get_widget_children
from lutris.util.test_config import setup_test_environment

setup_test_environment()

SCRIPT = {
    "runner": "wine",
    "version": "Standard (EUW)",
    "description": "",
    "notes": "",
    "credits": "",
}


def find_widgets(widget: Gtk.Widget, widget_type: type) -> list:
    found = [widget] if isinstance(widget, widget_type) else []
    for child in get_widget_children(widget):
        found += find_widgets(child, widget_type)
    return found


@skipIf(not os.environ.get("DISPLAY"), "requires a DISPLAY to create the widget")
class TestNotPlayableInstallers(TestCase):
    def get_box(self, is_playable):
        return InstallerScriptBox({**SCRIPT, "is_playable": is_playable})

    def get_install_button(self, box):
        (button,) = find_widgets(box, Gtk.Button)
        return button

    def test_not_playable_installer_is_flagged(self):
        box = self.get_box(False)
        labels = [label.get_text() for label in find_widgets(box, Gtk.Label)]
        self.assertIn("Not playable", labels)
        self.assertFalse(self.get_install_button(box).has_css_class("suggested-action"))

    def test_unrated_installer_is_not_flagged(self):
        for is_playable in (None, True):
            box = self.get_box(is_playable)
            labels = [label.get_text() for label in find_widgets(box, Gtk.Label)]
            self.assertNotIn("Not playable", labels)
            self.assertTrue(self.get_install_button(box).has_css_class("suggested-action"))
