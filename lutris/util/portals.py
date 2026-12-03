import os
from collections.abc import Callable, Iterable
from functools import partial
from gettext import gettext as _
from pathlib import Path

from gi.repository import Gio, GLib, GObject

from lutris.gui.widgets.utils import open_uris
from lutris.util.jobs import schedule_at_idle
from lutris.util.log import logger

PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH = "/org/freedesktop/portal/desktop"

PortalErrorFunction = Callable[[GLib.Error], None]


class TrashPortal(GObject.Object):
    portal_interface = "org.freedesktop.portal.Trash"
    _dbus_proxy = None

    CompletionFunction = Callable[[], None]
    ErrorFunction = Callable[[Exception], None]

    def __init__(
        self,
        file_paths: Iterable[str],
        completion_function: CompletionFunction | None = None,
        error_function: ErrorFunction | None = None,
    ):
        super().__init__()
        self.file_paths = list(file_paths)
        self.completion_function = completion_function
        self.error_function = error_function
        # file_paths is preserved for error messages; _pending_paths holds the
        # files we have not dispatched yet - each is popped as we hand it off,
        # and travels as user_data until its callback runs. _failed_paths
        # collects the ones we could not trash at all.
        self._pending_paths = list(self.file_paths)
        self._failed_paths: list[str] = []
        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.NONE,
            None,
            PORTAL_BUS_NAME,
            PORTAL_OBJECT_PATH,
            self.portal_interface,
            None,
            self._new_for_bus_cb,
        )

    def _new_for_bus_cb(self, obj, result):
        try:
            proxy = obj.new_for_bus_finish(result)
        except GLib.Error as ex:
            logger.warning(
                "Could not connect to the Trash portal (%s); falling back to g_file_trash_async().",
                ex.message,
            )
        else:
            if proxy:
                self._dbus_proxy = proxy
            else:
                logger.warning("Could not connect to the Trash portal; falling back to g_file_trash_async().")
        self._trash_next_file()

    def _trash_next_file(self):
        """Trash the next file in the list, then re-invoked from
        _call_cb since TrashFile accepts only a single fd per call."""
        if not self._pending_paths:
            self._report_result()
            return

        file_path = self._pending_paths.pop(0)

        if self._dbus_proxy is None:
            self._fallback_trash(file_path)
            return

        try:
            fds_in = Gio.UnixFDList.new()
            flags = os.O_RDONLY | os.O_PATH | os.O_CLOEXEC
            # You'd think you could use O_NOFOLLOW for any file, but
            # I find TrashFile fails. We don't want to trash the link target
            # in any case.
            if os.path.islink(file_path):
                flags |= os.O_NOFOLLOW
            file_handle = os.open(file_path, flags)
            fds_in.append(file_handle)

            self._dbus_proxy.call_with_unix_fd_list(
                "TrashFile",
                GLib.Variant.new_tuple(
                    GLib.Variant.new_handle(0),
                ),
                Gio.DBusCallFlags.NONE,
                GObject.G_MAXINT,
                fds_in,
                None,
                self._call_cb,
                file_path,
            )
        except Exception as ex:
            # The portal could not even be asked about this file; g_file_trash()
            # needs no file descriptor, so it may still succeed.
            logger.warning(
                "Could not ask the Trash portal to trash '%s' (%s); falling back to g_file_trash_async().",
                file_path,
                ex,
            )
            self._fallback_trash(file_path)

    def _call_cb(self, obj, result, file_path):
        failure_reason = None
        try:
            values = obj.call_with_unix_fd_list_finish(result)
        except GLib.Error as ex:
            failure_reason = ex.message
        else:
            if values and values[0][0] == 0:
                failure_reason = "portal returned failure"

        if failure_reason is not None:
            logger.warning(
                "Trash portal refused '%s' (%s); falling back to g_file_trash_async().",
                file_path,
                failure_reason,
            )
            self._fallback_trash(file_path)
        else:
            self._trash_next_file()

    def _fallback_trash(self, file_path: str) -> None:
        try:
            gfile = Gio.File.new_for_path(file_path)
            gfile.trash_async(GLib.PRIORITY_DEFAULT, None, self._fallback_cb, file_path)
        except Exception as ex:
            logger.exception("Fallback trash of '%s' failed to start: %s", file_path, ex)
            self._failed_paths.append(file_path)
            self._trash_next_file()

    def _fallback_cb(self, obj, result, file_path):
        try:
            obj.trash_finish(result)
        except GLib.Error as ex:
            logger.exception("Failed to trash '%s': %s", file_path, ex.message)
            self._failed_paths.append(file_path)
        self._trash_next_file()

    def _report_result(self) -> None:
        """Invoked once every file has been trashed or has failed; reports an
        error if any of them failed, and completion only if none did."""
        if not self._failed_paths:
            self.report_completion()
        elif len(self._failed_paths) == 1:
            self.report_error(
                RuntimeError(
                    _("'%s' could not be moved to the trash. You will need to delete it yourself.")
                    % self._failed_paths[0]
                )
            )
        else:
            self.report_error(
                RuntimeError(
                    _("The items could not be moved to the trash. You will need to delete them yourself:\n%s")
                    % "\n".join(self._failed_paths)
                )
            )

    def report_error(self, error: Exception) -> None:
        if self.error_function:
            schedule_at_idle(self.error_function, error)
        else:
            logger.exception("Failed to trash %s: %s", ", ".join(self.file_paths), error, exc_info=error)

    def report_completion(self):
        if self.completion_function:
            schedule_at_idle(self.completion_function)


class FileManagerPortal(GObject.Object):
    """Wrapper to invoke the File Manager DBus Interface methods
    The File Manager DBus Interface is documented on freedesktop.org
    at https://wiki.freedesktop.org/Specifications/file-manager-interface/

    This DBus interface can interact with the default desktop file manager WITHOUT
    dependencies on any particular file manager
    """

    FILE_MANAGER_BUS_NAME = "org.freedesktop.FileManager1"
    FILE_MANAGER_OBJECT_PATH = "/org/freedesktop/FileManager1"
    FILE_MANAGER_INTERFACE = "org.freedesktop.FileManager1"
    DBUS_TIMEOUT_MILLISEC = 5000  # Timeout if the file manager isn't opened in 5 seconds

    DBusCreateFinish = Callable[["FileManagerPortal"], None]

    _file_manager_proxy = None
    _proxy_not_created_msg = ""

    def __init__(
        self,
        completion_function: Callable[[], None] | None = None,
        error_function: PortalErrorFunction | None = None,
        dbus_create_finish: DBusCreateFinish | None = None,
    ):
        """
        Create a FileManager DBusProxy object that can invoke method on the FileManager1
        interface.
        :param: dbus_create_finish when set to a callable, creates the DBusProxy asynchrounously
                The callable is invoked after the DBusProxy new_for_bus method completes
                When set to None, the DBusProxy is created synchronously and the caller is responsible
                for invoking any calls to DBus methods on the proxy
        """
        super().__init__()
        self._completion_function = completion_function
        self._error_function = error_function
        self._file_manager_proxy: None | Gio.DBusProxy = None
        self._proxy_not_created_msg: str = ""

        if dbus_create_finish:
            Gio.DBusProxy.new_for_bus(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.NONE,
                None,
                self.FILE_MANAGER_BUS_NAME,
                self.FILE_MANAGER_OBJECT_PATH,
                self.FILE_MANAGER_INTERFACE,
                None,
                partial(self._file_manager_dbus_available, dbus_create_finish),
            )
        else:
            try:
                self._file_manager_proxy = Gio.DBusProxy.new_for_bus_sync(
                    Gio.BusType.SESSION,
                    Gio.DBusProxyFlags.NONE,
                    None,
                    self.FILE_MANAGER_BUS_NAME,
                    self.FILE_MANAGER_OBJECT_PATH,
                    self.FILE_MANAGER_INTERFACE,
                    None,
                )
            except GLib.Error as ex:
                self._proxy_not_created_msg = (
                    'Could not connect to the "%s" Bus.\nError:(%s)\nFalling back to xdg-open.'
                    % (
                        self.FILE_MANAGER_BUS_NAME,
                        ex.message,
                    )
                )
                logger.warning(self._proxy_not_created_msg)

    def show_items(self, file_paths: Iterable[Path]):
        """
        Invokes the ShowItem method on the "org.freedesktop.FileManager1" in order
        to open the file manager at the directory containing the specified file and then
        select the specified file if it is a regular file.
        If the path is a directory it is open directly without any selection of a file
        """
        METHOD_NAME = "ShowItems"
        if self._file_manager_proxy:
            self._file_manager_proxy.call(
                METHOD_NAME,
                GLib.Variant.new_tuple(
                    GLib.Variant.new_strv(list(map(str, file_paths))),
                    GLib.Variant.new_string(""),
                ),
                Gio.DBusCallFlags.NONE,
                self.DBUS_TIMEOUT_MILLISEC,
                None,
                self._show_items_result,
                file_paths,
            )
        else:
            if self._error_function:
                self._error_function(GLib.Error(self._proxy_not_created_msg))
            local_dirs = [str(file_path) if file_path.is_dir() else str(file_path.parent) for file_path in file_paths]
            open_uris(local_dirs)

    # Fallback to use open_uri if FileManager1 dbus isn't available
    def _file_manager_dbus_available(self, dbus_available_function, obj, result):
        """
        Invoked to get the DBus proxy that can invoke method on the org.freedesktop.FileManager1
        interface
        """
        try:
            self._file_manager_proxy = obj.new_for_bus_finish(result)
        except GLib.Error as ex:
            self._proxy_not_created_msg = (
                'Could not connect to the "%s" Bus.\nError:(%s)\nFalling back to xdg-open.'
                % (
                    self.FILE_MANAGER_BUS_NAME,
                    ex.message,
                )
            )
            logger.warning(self._proxy_not_created_msg)
        else:
            if not self._file_manager_proxy:
                self._proxy_not_created_msg = 'DBus "%s" is not available; falling back to xdg-open.' % (
                    self.FILE_MANAGER_BUS_NAME,
                )
                logger.warning(self._proxy_not_created_msg)

        # Invoke callback to indicate that the DBus async creation has finished
        dbus_available_function(self)

    def _show_items_result(self, obj: Gio.DBusProxy, result: Gio.AsyncResult, *file_path_tup: Iterable[Path]):
        """
        Result method which is invoked after the ShowItems callback has completed or failed
        """
        try:
            # The ShowItems method doesn't return a value
            # The check just makes sure that an issue hasn't occured when invoking the DBus operation
            _ = obj.call_finish(result)
        except GLib.Error as ex:
            logger.warning(
                'Failed to invoke "ShowItems" method for Interface %s\nError: %s; falling back to xdg-open.',
                self.FILE_MANAGER_INTERFACE,
                ex,
            )
            if self._error_function:
                self._error_function(ex)
            local_dirs = [
                str(file_path) if file_path.is_dir() else str(file_path.parent) for file_path in file_path_tup[0]
            ]
            open_uris(local_dirs)

        if self._completion_function:
            self._completion_function()
