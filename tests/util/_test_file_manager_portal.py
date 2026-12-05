"""Tests the Open Folder containing the file in File Manager and then select the file functionality"""

import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import DEFAULT, MagicMock, patch

from gi.repository import Gio, GLib

from lutris.util.portals import FileManagerPortal


class _FileManagerPortalAsyncResult:
    pass


class _TestFileManagerProxy:
    def __init__(
        self,
        raise_on_new_for_bus_finish: bool = False,
        none_on_new_for_bus_finish: bool = False,
        raise_on_call_finish: bool = False,
    ):
        self._raise_on_bus_finish = raise_on_new_for_bus_finish
        self._none_on_bus_finish = none_on_new_for_bus_finish
        self._raise_on_call_finish = raise_on_call_finish

    def new_for_bus_finish(self, result):
        # Raise an error in the async case when the raise_on_bus_finish flag is set
        if self._raise_on_bus_finish:
            raise GLib.Error("Error creating DBusProxy")
        return self if not self._none_on_bus_finish else None

    def call(self, method_name, parameters, flags, timeout_msec, cancellable=None, callback=None, user_data=None):
        if callback:
            callback(self, _FileManagerPortalAsyncResult(), user_data)
        else:
            raise ValueError("DBus proxy call is missing `callback` param")

    def call_finish(self, result):
        if self._raise_on_call_finish:
            raise GLib.Error("Error invoking method on DBusProxy")
        return None


def create_dbus_proxy_sync(
    raise_on_new_for_bus_finish: bool = False,
    none_on_new_for_bus_finish: bool = False,
    raise_on_call_finish: bool = False,
):
    def _wrapper(bus_type, flags, info, name, object_path, interface_name, cancellable=None):
        if raise_on_new_for_bus_finish:
            raise GLib.Error("Error creating DBusProxy")
        elif none_on_new_for_bus_finish:
            return None
        return _TestFileManagerProxy(
            raise_on_call_finish=raise_on_call_finish,
        )

    return _wrapper


TEST_FILE_PATHS = [Path("foo"), Path("bar")]


def _open_wrapper(file_path, *args, **kwargs):
    if file_path in TEST_FILE_PATHS:
        return -1
    return DEFAULT


def _close_wrapper(fd):
    if fd == -1:
        return None
    return DEFAULT


class TestFileManagerPortal(TestCase):
    def setUp(self) -> None:
        super().setUp()
        self._mock_os_open = MagicMock(side_effect=_open_wrapper, wraps=os.open)
        self._mock_os_close = MagicMock(side_effect=_close_wrapper, wraps=os.close)

    def test_file_manager_portal_does_not_invoke_launch_default_for_uri_on_success(self):
        with (
            patch.object(Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync()) as _mock_fm_proxy,
            patch.object(
                Gio.UnixFDList,
                "new_from_array",
            ) as _mock_fd_list,
            patch("os.open", self._mock_os_open) as _mock_os_open,
            patch("os.close", self._mock_os_close) as _mock_os_close,
        ):
            portal = FileManagerPortal()
            with patch.object(portal, "_launch_default_for_uri") as mock_open_uri:
                portal.show_items(TEST_FILE_PATHS)
                mock_open_uri.assert_not_called()

    def test_file_manager_portal_with_empty_path_does_not_invoke_launch_default_for_uri(self):
        with (
            patch.object(Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync()) as _mock_fm_proxy,
            patch.object(
                Gio.UnixFDList,
                "new_from_array",
            ) as _mock_fd_list,
            patch("os.open", self._mock_os_open) as _mock_os_open,
            patch("os.close", self._mock_os_close) as _mock_os_close,
        ):
            portal = FileManagerPortal()
            with patch.object(portal, "_launch_default_for_uri") as mock_open_uri:
                portal.show_items([])
                mock_open_uri.assert_not_called()

    def test_file_manager_portal_without_dbus_proxy_invokes_launch_default_for_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(raise_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch.object(
                Gio.UnixFDList,
                "new_from_array",
            ) as _mock_fd_list,
            patch("os.open", self._mock_os_open) as _mock_os_open,
            patch("os.close", self._mock_os_close) as _mock_os_close,
        ):
            portal = FileManagerPortal()
            with patch.object(portal, "_launch_default_for_uri") as mock_open_uri:
                portal.show_items([TEST_FILE_PATHS[1]])
                mock_open_uri.assert_called_once()

    def test_file_manager_portal_with_none_dbus_proxy_invokes_launch_default_for_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(none_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch.object(
                Gio.UnixFDList,
                "new_from_array",
            ) as _mock_fd_list,
            patch("os.open", self._mock_os_open) as _mock_os_open,
            patch("os.close", self._mock_os_close) as _mock_os_close,
        ):
            portal = FileManagerPortal()
            with patch.object(portal, "_launch_default_for_uri") as mock_open_uri:
                portal.show_items([TEST_FILE_PATHS[1]])
                mock_open_uri.assert_called_once()

    def test_file_manager_portal_invokes_launch_default_for_uri_on_method_error(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(raise_on_call_finish=True)
            ) as _mock_fm_proxy,
            patch.object(
                Gio.UnixFDList,
                "new_from_array",
            ) as _mock_fd_list,
            patch("os.open", self._mock_os_open) as _mock_os_open,
            patch("os.close", self._mock_os_close) as _mock_os_close,
        ):
            portal = FileManagerPortal()
            with patch.object(portal, "_launch_default_for_uri") as mock_open_uri:
                portal.show_items(TEST_FILE_PATHS)
                mock_open_uri.assert_called_once()
