"""Module to deal with various aspects of displays"""

from __future__ import annotations

# isort:skip_file
import abc
import enum
import os
import subprocess
from typing import Any

try:
    from dbus.exceptions import DBusException

    DBUS_AVAILABLE = True
except ImportError:
    DBUS_AVAILABLE = False

from gi.repository import Gdk, GLib, Gio

from lutris.util import cache_single
from lutris.settings import DEFAULT_RESOLUTION_HEIGHT, DEFAULT_RESOLUTION_WIDTH
from lutris.util.log import logger
from lutris.util.suspend_inhibitor import SuspendInhibitor


def get_default_dpi() -> int:
    """Computes the DPI to use for the primary monitor
    which we pass to WINE."""
    display = Gdk.Display.get_default()
    if display:
        monitors = display.get_monitors()
        if monitors.get_n_items() > 0:
            monitor = monitors.get_item(0)
            if not monitor:
                return 96
            scale = monitor.get_scale_factor()
            dpi = 96 * scale
            return int(dpi)
    return 96


@cache_single
def is_display_x11() -> bool:
    """True if the default GDK display is X11-based (native X11 or XWayland)."""
    display = Gdk.Display.get_default()
    return "x11" in type(display).__name__.casefold()


class DisplayManager(abc.ABC):
    """Abstract interface implemented by the supported display backends:
    MutterDisplayManager (DBus, Wayland-aware) and LegacyDisplayManager (xrandr, X11).

    Default implementations of get_display_names and get_current_resolution use
    GDK; the concrete backends override both to stay self-consistent with the
    same data source they use for the abstract methods below."""

    def get_display_names(self) -> list[str]:
        """Return connector names of connected displays."""
        display = Gdk.Display.get_default()
        if not display:
            return []
        monitors = display.get_monitors()
        names: list[str] = []
        for i in range(monitors.get_n_items()):
            monitor = monitors.get_item(i)
            if monitor and (connector := monitor.get_connector()):
                names.append(connector)
        return names

    @abc.abstractmethod
    def get_resolutions(self) -> list[str]:
        """Return available resolutions, formatted "WIDTHxHEIGHT"."""

    def get_current_resolution(self) -> tuple[str, str]:
        """Return the current resolution (width, height) of the primary display.

        BUG: under fractional desktop scaling this reports the wrong number.
        GDK 4.10 exposes only the integer scale_factor (Gdk.Monitor.get_scale,
        a float, was added in GDK 4.14). For 125% scaling on a 1080p panel,
        get_geometry returns a 1536x864 logical size and get_scale_factor
        returns 1, so width*scale_factor = 1536x864 instead of the physical
        1920x1080. KDE/Wayland exposes the same bug from the other side via
        XWayland's upscaled virtual canvas. Both concrete subclasses override
        this with backend-specific logic that recovers the physical mode
        (xrandr uses XWayland's EDID preferred_mode; Mutter pulls the current
        mode list from DBus)."""
        display = Gdk.Display.get_default()
        if display:
            monitors = display.get_monitors()
            if monitors.get_n_items() > 0:
                monitor = monitors.get_item(0)
                if monitor:
                    geom = monitor.get_geometry()
                    scale = monitor.get_scale_factor()
                    return str(geom.width * scale), str(geom.height * scale)
        return str(DEFAULT_RESOLUTION_WIDTH), str(DEFAULT_RESOLUTION_HEIGHT)

    @abc.abstractmethod
    def set_resolution(self, resolution: Any) -> None:
        """Apply a resolution string to the primary display, or a backend-specific
        config list (as returned by get_config) to all displays."""

    @abc.abstractmethod
    def get_config(self) -> list[Any]:
        """Return the current display configuration; can be passed back to set_resolution."""


@cache_single
def get_display_manager() -> DisplayManager:
    """Return the appropriate display manager instance, lazily constructed and
    cached. Defaults to Mutter if available — this is the only backend that
    supports Wayland.
    """
    # Imported here to avoid a circular import: the concrete classes inherit from
    # DisplayManager defined above, so they import this module at their top level.
    from lutris.util.graphics.displayconfig import MutterDisplayManager
    from lutris.util.graphics.xrandr import LegacyDisplayManager

    if DBUS_AVAILABLE:
        try:
            return MutterDisplayManager()
        except DBusException as ex:
            logger.debug("Mutter DBus service not reachable: %s", ex)
        except Exception as ex:  # pylint: disable=broad-except
            logger.exception("Failed to instantiate MutterDisplayConfig. Please report with exception: %s", ex)
    else:
        logger.error("DBus is not available, Lutris was not properly installed.")

    return LegacyDisplayManager()


class DesktopEnvironment(enum.Enum):
    """Enum of desktop environments."""

    PLASMA = 0
    MATE = 1
    XFCE = 2
    DEEPIN = 3
    UNKNOWN = 999


# These desktop environment use a compositor that can be detected with a specific
# command, and which provide a definite answer; the DE can be asked to start and stop it..
_compositor_commands_by_de = {
    DesktopEnvironment.MATE: {
        "check": ["gsettings", "get", "org.mate.Marco.general", "compositing-manager"],
        "active_result": b"true\n",
        "stop_compositor": ["gsettings", "set", "org.mate.Marco.general", "compositing-manager", "false"],
        "start_compositor": ["gsettings", "set", "org.mate.Marco.general", "compositing-manager", "true"],
    },
    DesktopEnvironment.XFCE: {
        "check": ["xfconf-query", "--channel=xfwm4", "--property=/general/use_compositing"],
        "active_result": b"true\n",
        "stop_compositor": ["xfconf-query", "--channel=xfwm4", "--property=/general/use_compositing", "--set=false"],
        "start_compositor": ["xfconf-query", "--channel=xfwm4", "--property=/general/use_compositing", "--set=true"],
    },
    DesktopEnvironment.DEEPIN: {
        "check": [
            "dbus-send",
            "--session",
            "--dest=com.deepin.WMSwitcher",
            "--type=method_call",
            "--print-reply=literal",
            "/com/deepin/WMSwitcher",
            "com.deepin.WMSwitcher.CurrentWM",
        ],
        "active_result": b"deepin wm\n",
        "stop_compositor": [
            "dbus-send",
            "--session",
            "--dest=com.deepin.WMSwitcher",
            "--type=method_call",
            "/com/deepin/WMSwitcher",
            "com.deepin.WMSwitcher.RequestSwitchWM",
        ],
        "start_compositor": [
            "dbus-send",
            "--session",
            "--dest=com.deepin.WMSwitcher",
            "--type=method_call",
            "/com/deepin/WMSwitcher",
            "com.deepin.WMSwitcher.RequestSwitchWM",
        ],
    },
}

# These additional compositors can be detected by looking for their process,
# and must be started more directly.
_non_de_compositor_commands = [
    {
        "check": ["pgrep", "picom"],
        "stop_compositor": ["pkill", "picom"],
        "start_compositor": ["picom", ""],
        "run_in_background": True,
    },
    {
        "check": ["pgrep", "compton"],
        "stop_compositor": ["pkill", "compton"],
        "start_compositor": ["compton", ""],
        "run_in_background": True,
    },
]


def get_desktop_environment() -> DesktopEnvironment | None:
    """Converts the value of the DESKTOP_SESSION environment variable
    to one of the constants in the DesktopEnvironment class.
    Returns None if DESKTOP_SESSION is empty or unset.
    """
    desktop_session = os.environ.get("DESKTOP_SESSION", "").lower()
    if not desktop_session:
        return None
    if desktop_session.endswith("mate"):
        return DesktopEnvironment.MATE
    if desktop_session.endswith("xfce"):
        return DesktopEnvironment.XFCE
    if desktop_session.endswith("deepin"):
        return DesktopEnvironment.DEEPIN
    if "plasma" in desktop_session:
        return DesktopEnvironment.PLASMA
    return DesktopEnvironment.UNKNOWN


def _get_command_output(command: list[str]) -> bytes | None:
    """Some rogue function that gives no shit about residing in the correct module.
    Raises TimeoutExpired if the command hangs."""
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=5).stdout
    except FileNotFoundError:
        logger.error("Unable to run command, %s not found", command[0])

    return None


def is_compositing_enabled() -> bool:
    """Checks whether compositing is currently disabled or enabled.
    Returns True for enabled, False for disabled or if we didn't recognize
    the compositor, or if it doesn't answer.
    """

    desktop_environment = get_desktop_environment()
    try:
        if desktop_environment in _compositor_commands_by_de:
            command_set = _compositor_commands_by_de[desktop_environment]
            return _check_compositor_active(command_set)

        for command_set in _non_de_compositor_commands:
            if _check_compositor_active(command_set):
                return True
    except subprocess.TimeoutExpired as ex:
        logger.error("Unable to check if compositing is enabled: %s", ex)

    # No compositor detected
    return False


def _check_compositor_active(command_set: dict[str, Any]) -> bool:
    """Applies the 'check' command; and returns whether the result
    was the desired 'active_result'; if that is omitted, we check for
    any result at all."""
    command = command_set["check"]
    result = _get_command_output(command)

    if "active_result" in command_set:
        return bool(result == command_set["active_result"])

    return result != b""


# One element is appended to this for every invocation of disable_compositing:
# True if compositing has been disabled, False if not. enable_compositing
# removes the last element, and only re-enables compositing if that element
# was True.
_COMPOSITING_DISABLED_STACK = []


@cache_single
def _get_compositor_commands() -> tuple[list[str] | None, list[str] | None, bool]:
    """Returns the commands to enable/disable compositing on the current
    desktop environment as a 3-tuple: start command, stop-command and
    a flag to indicate if we need to run the commands in the background.

    Raises TimeoutExpired if a check hangs, so that "no compositor" is not cached in that case.
    """
    desktop_environment = get_desktop_environment()
    command_set = None
    if desktop_environment is not None:
        command_set = _compositor_commands_by_de.get(desktop_environment)

    if not command_set:
        for c in _non_de_compositor_commands:
            if _check_compositor_active(c):
                command_set = c
                break

    if command_set:
        start_compositor: list[str] = command_set["start_compositor"]
        stop_compositor: list[str] = command_set["stop_compositor"]
        run_in_background = bool(command_set.get("run_in_background"))
        return start_compositor, stop_compositor, run_in_background

    return None, None, False


def _run_command(*command: str, run_in_background: bool = False) -> subprocess.Popen[bytes] | None:
    """Random _run_command lost in the middle of the project,
    are you lost little _run_command?
    """
    try:
        if not run_in_background:
            return subprocess.Popen(  # pylint: disable=consider-using-with
                command,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
        return subprocess.Popen(  # pylint: disable=consider-using-with
            " ".join(command),
            stdin=subprocess.DEVNULL,
            close_fds=True,
            shell=True,
            start_new_session=True,
        )
    except FileNotFoundError:
        logger.error("FileNotFoundError when running command: %s", command)

    return None


def disable_compositing() -> None:
    """Disable compositing if not already disabled."""
    compositing_enabled = is_compositing_enabled()
    if any(_COMPOSITING_DISABLED_STACK):
        compositing_enabled = False
    stop_compositor = None
    if compositing_enabled:
        try:
            _, stop_compositor, background = _get_compositor_commands()
        except subprocess.TimeoutExpired as ex:
            # Compositing stays on, so enable_compositing() must not start a second compositor
            logger.error("Unable to find out how to disable compositing: %s", ex)
            compositing_enabled = False
    _COMPOSITING_DISABLED_STACK.append(compositing_enabled)
    if stop_compositor:
        _run_command(*stop_compositor, run_in_background=background)


def enable_compositing() -> None:
    """Re-enable compositing if the corresponding call to disable_compositing
    disabled it."""

    if not _COMPOSITING_DISABLED_STACK:
        logger.debug("enable_compositing() called without a matching disable_compositing()")
        return
    compositing_disabled = _COMPOSITING_DISABLED_STACK.pop()
    if not compositing_disabled:
        return
    start_compositor, _, background = _get_compositor_commands()
    if start_compositor:
        _run_command(*start_compositor, run_in_background=background)


class DBusScreenSaverInhibitor:
    """Keeps the screen on and the computer awake while a game is running.

    This is separate from SuspendInhibitor on purpose: that one can let the desktop lock while it
    prevents suspending, which is what downloads need. Games need the screen on as well, and GTK
    doesn't achieve that on every desktop. For those, one can declare a D-Bus interface which
    requires the Inhibit() and UnInhibit() methods to be exposed. Without one, or if it fails,
    this falls back to a SuspendInhibitor that also keeps the screen on."""

    def __init__(self) -> None:
        self.proxy: Any = None

    def set_dbus_iface(self, name: str, path: str, interface: str, bus_type: Gio.BusType = Gio.BusType.SESSION) -> None:
        """Sets a dbus proxy to be used instead of the SuspendInhibitor, this
        method can raise an exception."""
        self.proxy = Gio.DBusProxy.new_for_bus_sync(
            bus_type, Gio.DBusProxyFlags.NONE, None, name, path, interface, None
        )

    def inhibit(self, game_name: str) -> int | SuspendInhibitor:
        """Inhibit the screensaver and suspend.
        Returns a cookie that must be passed to the corresponding uninhibit() call: a number
        from D-Bus, or the SuspendInhibitor if that is used."""
        reason = "Running game: %s" % game_name

        if self.proxy:
            try:
                cookie: int = self.proxy.Inhibit("(ss)", "Lutris", reason)
                if cookie:
                    return cookie
                # D-Bus call succeeded but returned no cookie
                logger.warning("D-Bus screensaver inhibit returned no cookie, falling back to GTK")
            except Exception as ex:
                logger.warning("Failed to inhibit screensaver via D-Bus, falling back to GTK: %s", ex)

        # One for each game, as several can run at the same time
        suspend_inhibitor = SuspendInhibitor(reason, keep_screen_on=True)
        suspend_inhibitor.start()
        return suspend_inhibitor

    def uninhibit(self, cookie: int | SuspendInhibitor) -> None:
        """Undo a call of inhibit(). Takes the cookie it returned."""
        if isinstance(cookie, SuspendInhibitor):
            cookie.stop()
            return

        try:
            self.proxy.UnInhibit("(u)", cookie)
        except Exception as ex:
            logger.warning("Failed to uninhibit screensaver via D-Bus: %s", ex)


def _get_suspend_inhibitor() -> DBusScreenSaverInhibitor:
    """Return the inhibitor for running games, set up for the current desktop.
    If the required interface isn't available, it will default to GTK's
    implementation."""
    desktop_environment = get_desktop_environment()
    inhibitor = DBusScreenSaverInhibitor()

    # Build list of D-Bus interfaces to try in order of preference
    interfaces_to_try = []

    if desktop_environment is DesktopEnvironment.MATE:
        interfaces_to_try.append(("org.mate.ScreenSaver", "/", "org.mate.ScreenSaver"))
    elif desktop_environment is DesktopEnvironment.XFCE:
        # Try XFCE-specific interface first, then fall back to freedesktop.
        # Some XFCE setups use xfce4-screensaver (org.xfce.ScreenSaver),
        # others use light-locker or other lockers (org.freedesktop.ScreenSaver).
        interfaces_to_try.append(("org.xfce.ScreenSaver", "/", "org.xfce.ScreenSaver"))
        interfaces_to_try.append(
            ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver")
        )

    for name, path, interface in interfaces_to_try:
        try:
            inhibitor.set_dbus_iface(name, path, interface)
        except GLib.Error as err:
            logger.debug("D-Bus interface %s not available: %s", name, err)
            continue
        # Creating a proxy succeeds even when no service owns the name, so
        # only keep it if something is actually there to answer our calls.
        if not inhibitor.proxy.get_name_owner():
            logger.debug("D-Bus interface %s has no owner, skipping it", name)
            inhibitor.proxy = None
            continue
        logger.debug("Using D-Bus screensaver interface: %s", name)
        return inhibitor

    # No D-Bus interface available, will use GTK fallback
    return inhibitor


SCREEN_SAVER_INHIBITOR = _get_suspend_inhibitor()
