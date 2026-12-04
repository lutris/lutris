import os
import subprocess
from collections.abc import Callable, Iterable
from gettext import gettext as _
from pathlib import Path
from typing import Sequence

from gi.repository import Gio, GLib, GObject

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


def _open_uri_bus_name() -> str:
    return "org.freedesktop.portal.Desktop"


def _open_uri_object_path() -> str:
    return "/org/freedesktop/portal/desktop"


def _open_uri_interface() -> str:
    return "org.freedesktop.portal.OpenURI"


def _open_uri_open_directory_method() -> str:
    return "OpenDirectory"


# NOTE: Cannot import `spawn` method from lutris/util/system.py as that import this file.
def _run_command(
    command: Sequence[str],
):
    """Use subprocess.run to invoke the xdg-open command"""
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as err:
        logger.exception("Failed to invoke command %s.\nError: %s" % (command, err))


class OpenURIPortal:
    """Wrapper to invoke the OpenURI DBus Interface methods
    Docs: https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.OpenURI.html

    This DBus interface can interact with the default desktop file manager WITHOUT
    dependencies on any particular file manager
    """

    DBUS_TIMEOUT_MILLISEC = 5000  # Timeout if the file browser isn't opened in 5 seconds

    DBusCreateFinish = Callable[["OpenURIPortal"], None]

    def __init__(self) -> None:
        """
        Create a OpenURI DBusProxy object that can invoke method on the portal
        interface.
        :param: dbus_create_finish when set to a callable, creates the DBusProxy asynchrounously
                The callable is invoked after the DBusProxy new_for_bus method completes
                When set to None, the DBusProxy is created synchronously and the caller is responsible
                for invoking any calls to DBus methods on the proxy
        """
        super().__init__()
        self._dbus_proxy: None | Gio.DBusProxy = None
        self._proxy_not_created_msg: str = ""

        try:
            # Using the DO_NOT_LOAD_PROPERTIES and DO_NOT_AUTO_START_AT_CONSTRUCTION proxy flags
            # to prevent the dbus from looking up the service properties while starting the file manager
            # This is done to prevent stalls when creating the DBusProxy itself.
            # https://api.pygobject.gnome.org/Gio-2.0/enum-DBusProxyFlags.html#gi.repository.Gio.DBusProxyFlags
            self._dbus_proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES | Gio.DBusProxyFlags.DO_NOT_AUTO_START_AT_CONSTRUCTION,
                None,
                _open_uri_bus_name(),
                _open_uri_object_path(),
                _open_uri_interface(),
                None,
            )
        except (GLib.Error, TypeError) as ex:
            self._proxy_not_created_msg = (
                'Could not connect to the "%s" Bus.\nError:(%s)\nFalling back to xdg-open.'
                % (
                    _open_uri_bus_name(),
                    str(ex),
                )
            )
            logger.exception(self._proxy_not_created_msg)

    def open_directory(self, file_paths: Sequence[Path]):
        """
        Invokes the OpenDirectory DBus methodto open the file browser
        at the directory containing the specified file and select that file.
        If the path is a directory, it is opened without any selection of a file
        """

        if self._dbus_proxy:
            parent_window = GLib.Variant.new_string("")
            fd_handle = GLib.Variant.new_handle(0)
            options = GLib.Variant.new_array(GLib.VariantType(r"{sv}"))
            for file_path in file_paths:
                # Use the O_PATH to not open the file, but only to perform operations
                # that act purely at the file descriptor level
                file_fd = os.open(file_path, os.O_PATH | os.O_CLOEXEC)
                fds_in = Gio.UnixFDList.new_from_array([file_fd])
                self._dbus_proxy.call_with_unix_fd_list(
                    _open_uri_open_directory_method(),
                    GLib.Variant.new_tuple(parent_window, fd_handle, options),
                    Gio.DBusCallFlags.NONE,
                    self.DBUS_TIMEOUT_MILLISEC,
                    fds_in,
                    None,
                    self._open_directory_result,
                    file_path,
                )
        else:
            # Fallback to use Gio.AppInfo.launch_uris
            # if the org.freedesktop.portal.OpenURI.OpenDirectory dbus isn't available
            for file_path in file_paths:
                file_dir = str(file_path) if file_path.is_dir() else str(file_path.parent)
                _run_command(["xdg-open", file_dir])

    def _open_directory_result(self, obj: Gio.DBusProxy, result: Gio.AsyncResult, file_path: Path):
        """
        Result method which is invoked after the OpenDirectory callback has completed or failed

        When run in a flatpak, the OpenDirectory method does not open a directory.
        To workaround the issue, the xdg_open command is always run for flatpaks
        """
        try:
            _ = obj.call_with_unix_fd_list_finish(result)
        except GLib.Error as ex:
            logger.warning(
                'Failed to invoke "%s" method for Interface %s\nError: %s; falling back to xdg-open.',
                _open_uri_open_directory_method(),
                _open_uri_interface(),
                ex,
            )

            file_dir = str(file_path) if file_path.is_dir() else str(file_path.parent)
            _run_command(["xdg-open", file_dir])
        else:
            # Workaround flatpak not opening directory
            if Path("/.flatpak-info").exists():
                file_dir = str(file_path) if file_path.is_dir() else str(file_path.parent)
                _run_command(["xdg-open", file_dir])
