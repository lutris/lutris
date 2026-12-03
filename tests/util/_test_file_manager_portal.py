"""Tests the Open Folder containing the file in File Manager and then select the file functionality"""

from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from gi.repository import Gio, GLib

from lutris.util.portals import FileManagerPortal


class _FileManagerAsyncResult:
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
            callback(self, _FileManagerAsyncResult(), user_data)
        else:
            raise ValueError("file_manager_proxy.call is missing `callback` param in show_items()")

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


def create_dbus_proxy_async(
    raise_on_new_for_bus_finish: bool = False,
    none_on_new_for_bus_finish: bool = False,
    raise_on_call_finish: bool = False,
):
    def _wrapper(bus_type, flags, info, name, object_path, interface_name, cancellable, callback):
        proxy = _TestFileManagerProxy(
            raise_on_new_for_bus_finish=raise_on_new_for_bus_finish,
            none_on_new_for_bus_finish=none_on_new_for_bus_finish,
            raise_on_call_finish=raise_on_call_finish,
        )
        callback(proxy, _FileManagerAsyncResult())
        return proxy

    return _wrapper


class TestFileManagerPortal(TestCase):
    def test_file_manager_portal_does_not_invoke_open_uri_on_success(self):
        with (
            patch.object(Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync()) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):
            mock_completion_cb = MagicMock(name="completion_callback")
            portal = FileManagerPortal(completion_function=mock_completion_cb)
            portal.show_items([Path("foo")])
            mock_open_uri.assert_not_called()
            mock_completion_cb.assert_called_once()

    def test_file_manager_portal_with_proxy_create_callback_creates_async(self):
        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy_async()) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):

            def dbus_available(_portal: FileManagerPortal):
                _portal.show_items([Path("foo"), Path("second_foo")])
                mock_open_uri.assert_not_called()
                mock_completion_cb.assert_called_once()

            mock_completion_cb = MagicMock(name="completion_callback")
            _portal = FileManagerPortal(completion_function=mock_completion_cb, dbus_create_finish=dbus_available)

    def test_file_manager_portal_with_empty_path_invokes_completion_callback(self):
        with (
            patch.object(Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy_async()) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):

            def dbus_available(_portal: FileManagerPortal):
                _portal.show_items([])
                mock_open_uri.assert_not_called()
                mock_completion_cb.assert_called_once()

            mock_completion_cb = MagicMock(name="completion_callback")
            _portal = FileManagerPortal(completion_function=mock_completion_cb, dbus_create_finish=dbus_available)

    def test_file_manager_portal_without_dbus_proxy_invokes_open_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(raise_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):
            portal = FileManagerPortal()
            portal.show_items([Path("bar")])
            mock_open_uri.assert_called_once()

    def test_file_manager_portal_async_without_dbus_proxy_invokes_open_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy_async(raise_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):

            def dbus_available(_portal: FileManagerPortal):
                _portal.show_items([Path("bar")])
                mock_open_uri.assert_called_once()

            _portal = FileManagerPortal(dbus_create_finish=dbus_available)

    def test_file_manager_portal_with_none_dbus_proxy_invokes_open_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(none_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):
            portal = FileManagerPortal()
            portal.show_items([Path("baz")])
            mock_open_uri.assert_called_once()

    def test_file_manager_portal_async_with_none_dbus_proxy_invokes_open_uri(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy_async(none_on_new_for_bus_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):

            def dbus_available(_portal: FileManagerPortal):
                _portal.show_items([Path("baz")])
                mock_open_uri.assert_called_once()

            _portal = FileManagerPortal(dbus_create_finish=dbus_available)

    def test_file_manager_portal_invokes_open_uri_on_method_error(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(raise_on_call_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):
            portal = FileManagerPortal()
            portal.show_items([Path("test_path")])
            mock_open_uri.assert_called_once()

    def test_file_manager_portal_async_invokes_open_uri_on_method_error(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus", new=create_dbus_proxy_async(raise_on_call_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):

            def dbus_available(_portal: FileManagerPortal):
                _portal.show_items([Path("test_path")])
                mock_open_uri.assert_called_once()

            _portal = FileManagerPortal(dbus_create_finish=dbus_available)

    def test_file_manager_portal_invokes_error_completion_cb_on_error(self):
        with (
            patch.object(
                Gio.DBusProxy, "new_for_bus_sync", new=create_dbus_proxy_sync(raise_on_call_finish=True)
            ) as _mock_fm_proxy,
            patch("lutris.util.portals.open_uris") as mock_open_uri,
        ):
            error_completion_mock = MagicMock(name="error_callback")
            portal = FileManagerPortal(error_function=error_completion_mock)
            portal.show_items([Path("test_path2"), Path("test_path3")])
            mock_open_uri.assert_called_once()
            error_completion_mock.assert_called_once()
