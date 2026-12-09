import os
from unittest import TestCase, skipIf
from unittest.mock import patch

from gi.repository import Gtk

from lutris.gui.config.runner_box import RunnerBox
from lutris.runners.runner import Runner
from lutris.util.test_config import setup_test_environment

setup_test_environment()


def installed_only_as_flatpak(flatpak_allowed=True, suppress_allowed=True, **kwargs):
    return flatpak_allowed


# Creating RunnerBox widgets requires a DISPLAY; see _test_runner_box.py
XDISPLAY_NOT_SET = not os.environ.get("DISPLAY", None)


@skipIf(XDISPLAY_NOT_SET, "Skipping RunnerBox test, The RunnerBox widgets requires a DISPLAY in order to be created.")
class RunnerBoxActionButtonTest(TestCase):
    def get_action_button(self, runner_name):
        with (
            patch.object(Runner, "can_uninstall", return_value=False),
            patch.object(Runner, "is_suppressed", return_value=False),
            patch.object(Runner, "is_installed", side_effect=installed_only_as_flatpak),
        ):
            box = RunnerBox(runner_name)
        return box.action_alignment.get_child()

    def test_flatpak_only_runner_offers_lutris_version(self):
        self.assertIsInstance(self.get_action_button("dolphin"), Gtk.MenuButton)

    def test_flatpak_only_steam_offers_only_to_hide(self):
        """Lutris can't install Steam, so there's no 'Install Lutris version' menu."""
        button = self.get_action_button("steam")
        self.assertNotIsInstance(button, Gtk.MenuButton)
        self.assertEqual(button.get_image().get_icon_name()[0], "edit-delete-symbolic")
