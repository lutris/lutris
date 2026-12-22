"""Tests that the system information is shown translated but copied in English."""

import os
from unittest import TestCase, skipIf
from unittest.mock import MagicMock, patch

from lutris.gui.config import sysinfo_box
from lutris.gui.config.sysinfo_box import SystemBox
from lutris.util.test_config import setup_test_environment

setup_test_environment()

SYSTEM_INFO = {"System": {"Arch": "x86_64"}}


def fake_gettext(message):
    return f"<{message}>"


@skipIf(not os.environ.get("DISPLAY"), "requires a DISPLAY to create the widget")
@patch.object(sysinfo_box, "gather_system_info_dict", return_value=SYSTEM_INFO)
@patch.object(sysinfo_box, "_", fake_gettext)
class SystemBoxTextTest(TestCase):
    def setUp(self):
        self.box = SystemBox()

    def test_copied_text_is_not_translated(self, _gather):
        clipboard = MagicMock()
        with patch.object(self.box, "get_clipboard", return_value=clipboard):
            self.box.on_copy_clicked(None)
        (text,), _kwargs = clipboard.set.call_args
        self.assertNotIn("<", text)
        self.assertRegex(text, r"(?m)^Vulkan support: (YES|NO)$")
        self.assertRegex(text, r"(?m)^In Flatpak: (YES|NO)$")
        self.assertIn("[System]\nArch: x86_64", text)

    def test_displayed_items_are_translated(self, _gather):
        items = self.box.get_items()
        features = items[: len(SystemBox.features_definitions)]
        self.assertIn("<Vulkan support>", [name for name, _text in features])
        for name, text in features:
            self.assertRegex(name, r"^<.*>$")
            self.assertIn(text, ("<YES>", "<NO>"))
