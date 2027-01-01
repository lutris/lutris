"""Test the GTK 4 tray fallback when a watcher has no rendering host."""

import unittest
from unittest.mock import MagicMock, patch

from gi.repository import Gio, GLib

from lutris.gui.widgets import status_icon


class TestStatusIconHost(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        application = MagicMock()
        application.get_dbus_connection.return_value = None
        self.icon = status_icon.LutrisStatusIcon(application)
        self.icon.connection = self.connection
        self.icon.registered = True

    def test_registered_watcher_without_host_does_not_make_icon_visible(self):
        self.connection.call_sync.return_value = GLib.Variant("(v)", (GLib.Variant("b", False),))
        with patch.object(status_icon.Gio, "bus_get_sync", return_value=self.connection):
            self.assertFalse(status_icon.supports_status_icon())
        self.assertFalse(self.icon.is_visible())

    def test_host_check_does_not_activate_watcher(self):
        self.connection.call_sync.return_value = GLib.Variant("(v)", (GLib.Variant("b", True),))
        with patch.object(status_icon.Gio, "bus_get_sync", return_value=self.connection):
            self.assertTrue(status_icon.supports_status_icon())
        self.connection.call_sync.assert_called_once()
        self.assertEqual(self.connection.call_sync.call_args.args[6], Gio.DBusCallFlags.NO_AUTO_START)

    def test_icon_visible_if_host_arrives_and_hidden_when_host_leaves(self):
        for present in (True, False, True):
            with self.subTest(present=present):
                self.connection.call_sync.return_value = GLib.Variant("(v)", (GLib.Variant("b", present),))
                self.assertEqual(self.icon.is_visible(), present)

    def test_passive_and_unregistered_icons_do_not_query_the_bus(self):
        self.icon.status = "Passive"
        self.assertFalse(self.icon.is_visible())
        self.icon.status = "Active"
        self.icon.registered = False
        self.assertFalse(self.icon.is_visible())
        self.connection.call_sync.assert_not_called()

    def test_invalid_non_boolean_property_is_not_an_active_host(self):
        self.connection.call_sync.return_value = GLib.Variant("(v)", (GLib.Variant("s", "false"),))
        with patch.object(status_icon.Gio, "bus_get_sync", return_value=self.connection):
            self.assertFalse(status_icon.supports_status_icon())
        self.assertFalse(self.icon.is_visible())

    def test_watcher_timeout_is_not_an_active_host(self):
        self.connection.call_sync.side_effect = GLib.Error.new_literal(
            Gio.io_error_quark(), "Timeout", Gio.IOErrorEnum.TIMED_OUT
        )
        with patch.object(status_icon.Gio, "bus_get_sync", return_value=self.connection):
            self.assertFalse(status_icon.supports_status_icon())
        self.assertFalse(self.icon.is_visible())

    def test_missing_session_bus_is_not_an_active_host(self):
        error = GLib.Error.new_literal(Gio.io_error_quark(), "No session bus", Gio.IOErrorEnum.FAILED)
        with (
            patch.object(status_icon.Gio, "bus_get_sync", side_effect=error),
            patch.object(status_icon.logger, "exception") as log_exception,
        ):
            self.assertFalse(status_icon.supports_status_icon())
        log_exception.assert_called_once()
