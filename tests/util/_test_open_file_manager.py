"""Tests the Open Folder containing the file in File Manager and then select the file functionality"""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from gi.repository import Gio, GLib

from lutris.gui.widgets.utils import open_file_manager_and_select_file


class _FileManagerAsyncResult:
    pass


class _FileManagerProxy:
    def __init__(
        self,
        callback,
        raise_on_new_for_bus_finish: bool = False,
        none_on_new_for_bus_finish: bool = False,
        raise_on_call_finish: bool = False,
    ):
        self._callback = callback
        self._raise_on_bus_finish = raise_on_new_for_bus_finish
        self._none_on_bus_finish = none_on_new_for_bus_finish
        self._raise_on_call_finish = raise_on_call_finish

    def __call__(self, local_file_path, *args):
        if self._callback:
            self._callback(self, _FileManagerAsyncResult(), local_file_path)
        else:
            raise ValueError("Callback is missing from open_file_mananger_and_select_file()")

    def new_for_bus_finish(self, result):
        if self._raise_on_bus_finish:
            raise GLib.Error("Error creating DBusProxy")
        return self if not self._none_on_bus_finish else None

    def call(self, method_name, parameters, flags, timeout_msec, cancellable=None, callback=None, user_data=None):
        if callback:
            callback(self, _FileManagerAsyncResult(), user_data)
        else:
            raise ValueError("file_manager_proxy.call is missing `callback` param in _check_file_manager_opened()")

    def call_finish(self, result):
        if self._raise_on_call_finish:
            raise GLib.Error("Error invoking method on DBusProxy")
        return None


class TestOpenFileManager(TestCase):
    def test_open_file_manager_does_not_invoke_open_uri_on_success(self):
        def create_dbus_proxy(
            bus_type, flags, info, name, object_path, interface_name, cancellable=None, callback=None, *user_data
        ):
            proxy = _FileManagerProxy(callback)
            proxy(*user_data)
            return proxy

        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy) as _mock_fm_proxy,
            patch("lutris.gui.widgets.utils.open_uri") as mock_open_uri,
        ):
            open_file_manager_and_select_file(Path("foo"))
            mock_open_uri.assert_not_called()

    def test_open_file_manager_without_dbus_proxy_invokes_open_uri(self):
        def create_dbus_proxy(
            bus_type, flags, info, name, object_path, interface_name, cancellable=None, callback=None, *user_data
        ):
            proxy = _FileManagerProxy(callback, raise_on_new_for_bus_finish=True)
            proxy(*user_data)
            return proxy

        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy) as _mock_fm_proxy,
            patch("lutris.gui.widgets.utils.open_uri") as mock_open_uri,
        ):
            open_file_manager_and_select_file(Path("foo"))
            mock_open_uri.assert_called_once()

    def test_open_file_manager_with_none_dbus_proxy_invokes_open_uri(self):
        def create_dbus_proxy(
            bus_type, flags, info, name, object_path, interface_name, cancellable=None, callback=None, *user_data
        ):
            proxy = _FileManagerProxy(callback, none_on_new_for_bus_finish=True)
            proxy(*user_data)
            return proxy

        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy) as _mock_fm_proxy,
            patch("lutris.gui.widgets.utils.open_uri") as mock_open_uri,
        ):
            open_file_manager_and_select_file(Path("bar"))
            mock_open_uri.assert_called_once()

    def test_open_file_manager_invokes_open_uri_on_method_error(self):
        def create_dbus_proxy(
            bus_type, flags, info, name, object_path, interface_name, cancellable=None, callback=None, *user_data
        ):
            proxy = _FileManagerProxy(callback, raise_on_call_finish=True)
            proxy(*user_data)
            return proxy

        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy) as _mock_fm_proxy,
            patch("lutris.gui.widgets.utils.open_uri") as mock_open_uri,
        ):
            open_file_manager_and_select_file(Path("bar"))
            mock_open_uri.assert_called_once()
