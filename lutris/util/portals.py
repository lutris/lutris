import os
from collections.abc import Callable, Iterable
from gettext import gettext as _
from pathlib import Path
from typing import Sequence

from gi.repository import Gio, GLib, GObject

from lutris.util.jobs import schedule_at_idle
from lutris.util.log import logger

PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH = "/org/freedesktop/portal/desktop"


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


class FileManagerPortal:
    """Wrapper to invoke the File Manager DBus Service methods
    Docs: https://wiki.freedesktop.org/Specifications/file-manager-interface/

    This DBus interface can interact with the default desktop file manager WITHOUT
    dependencies on any particular file manager
    """

    SERVICE_NAME = "org.freedesktop.FileManager1"
    OBJECT_PATH = "/org/freedesktop/FileManager1"
    INTERFACE_NAME = "org.freedesktop.FileManager1"
    METHOD_NAME = "ShowItems"

    DBUS_TIMEOUT_MILLISEC = 5000  # Timeout if the file browser isn't opened in 5 seconds

    def __init__(self) -> None:
        """
        Create a FileManager1 DBusProxy object that can invoke method on the portal
        interface.
        """
        self._dbus_proxy: None | Gio.DBusProxy = None

        try:
            # Using the DO_NOT_LOAD_PROPERTIES and DO_NOT_AUTO_START_AT_CONSTRUCTION proxy flags
            # to prevent the dbus from looking up the service properties while starting the file manager
            # This is done to prevent stalls when creating the DBusProxy itself.
            # https://api.pygobject.gnome.org/Gio-2.0/enum-DBusProxyFlags.html#gi.repository.Gio.DBusProxyFlags
            self._dbus_proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES | Gio.DBusProxyFlags.DO_NOT_AUTO_START_AT_CONSTRUCTION,
                None,
                self.SERVICE_NAME,
                self.OBJECT_PATH,
                self.INTERFACE_NAME,
                None,
            )
        except GLib.Error as ex:
            logger.exception(
                'Could not connect to the "%s" Bus.\nError:(%s)\nFalling back to xdg-open.'
                % (
                    self.SERVICE_NAME,
                    str(ex),
                )
            )

    def show_items(self, file_paths: Sequence[Path]):
        """
        Invokes the ShowItems DBus method to open the file browser
        at the directory containing the specified file/dir and select that file/dir.
        NOTE: If the file path is a directory, its parent directory is opened in the file browser
        and the directory name itself is selected.
        """

        if self._dbus_proxy:
            file_uris = GLib.Variant.new_strv(
                [Gio.File.new_for_path(str(file_path)).get_uri() for file_path in file_paths]
            )
            startup_id = GLib.Variant.new_string("")
            self._dbus_proxy.call(
                self.METHOD_NAME,
                GLib.Variant.new_tuple(file_uris, startup_id),
                Gio.DBusCallFlags.NONE,
                self.DBUS_TIMEOUT_MILLISEC,
                None,
                self._show_items_result,
                file_paths,
            )
        else:
            self._launch_default_for_uri(file_paths)

    def _show_items_result(self, obj: Gio.DBusProxy, result: Gio.AsyncResult, file_paths: Sequence[Path]):
        """
        Result method which is invoked after the ShowItems callback has completed or failed

        When run in a flatpak, the ShowItems method does not open a directory.
        To workaround the issue, the Gio.AppInfo.launch_default_for_uri method is used
        to open the directory.
        """
        try:
            _ = obj.call_finish(result)
        except GLib.Error as ex:
            logger.exception(
                'Failed to invoke "%s" method for Interface %s\nError: %s; falling back to xdg-open.',
                self.METHOD_NAME,
                self.INTERFACE_NAME,
                ex,
            )

            self._launch_default_for_uri(file_paths)

    @staticmethod
    def _launch_default_for_uri(file_paths: Sequence[Path]):
        """
        Attempt to open a File Browser for each file path based on the following algorithm
        If the path is a directory, open that path in the file browser
        Otherwise ff the path is a file, open the parent directory of that file in the file browser

        This method uses the `launch_default_for_uri` method documented at
        https://api.pygobject.gnome.org/Gio-2.0/interface-AppInfo.html#gi.repository.Gio.AppInfo.launch_default_for_uri

        """
        for file_path in file_paths:
            file_path = file_path.resolve()
            if not file_path.is_dir():
                file_path = file_path.parent
            file_uri = Gio.File.new_for_path(str(file_path)).get_uri()
            try:
                # `launch_default_for_uri`` can also raise GLib.Error according to the raw C documentation
                # https://docs.gtk.org/gio/type_func.AppInfo.launch_default_for_uri.html
                if not Gio.AppInfo.launch_default_for_uri(file_uri):
                    logger.warning('launch_default_for_uri() failed to open file manager for URI "%s"', file_uri)
            except GLib.Error as ex:
                logger.exception('launch_default_for_uri() raised exception for URI "%s"\nError: %s', file_uri, ex)
