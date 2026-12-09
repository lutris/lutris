import unittest
from unittest.mock import MagicMock, patch

from lutris.gui.widgets.status_icon import LutrisStatusIcon
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestStatusIconActivate(unittest.TestCase):
    def make_icon(self, application):
        with patch("lutris.gui.widgets.status_icon.supports_status_icon", return_value=False):
            return LutrisStatusIcon(application)

    def test_activate_without_main_window_builds_and_shows_it(self):
        application = MagicMock()
        application.window = None
        window = MagicMock()

        def activate():
            application.window = window

        application.activate.side_effect = activate
        self.make_icon(application).on_activate(None)
        window.present.assert_called_once_with()
        application.start_runtime_updates.assert_called_once_with()

    def test_activate_when_main_window_still_fails(self):
        application = MagicMock()
        application.window = None
        self.make_icon(application).on_activate(None)
        application.activate.assert_called_once_with()
        application.start_runtime_updates.assert_not_called()

    def test_activate_toggles_existing_window(self):
        application = MagicMock()
        application.window.get_visible.return_value = False
        self.make_icon(application).on_activate(None)
        application.window.show.assert_called_once_with()
        application.activate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
