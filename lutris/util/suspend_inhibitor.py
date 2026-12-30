"""Keeps the computer awake while Lutris is busy"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from gi.repository import Gio, Gtk

from lutris.util.jobs import schedule_at_idle
from lutris.util.log import logger

if TYPE_CHECKING:
    from lutris.gui.application import LutrisApplication


class SuspendInhibitor:
    """Prevents the computer from suspending from the first start() until the last stop(),
    or while at least one thread is inside the inhibit() context.

    There are two kinds of use, and the difference is on purpose:

    - Unattended work like downloads must only keep the computer from suspending. The user may
      well be away, so the screen should still turn off, and the desktop must still lock.
    - A game must also keep the screen on, as playing with a gamepad looks idle to the desktop.
      That takes keep_screen_on, but games should use display.SCREEN_SAVER_INHIBITOR: some
      desktops need D-Bus for this, and it falls back to this class on the others.

    So don't use SCREEN_SAVER_INHIBITOR for downloads: it would leave the desktop unlocked.

    All instances share a single GTK inhibition that covers what they need together. With KDE's
    desktop portal, a second one from the same application is dropped right away, so a game
    started during a download would not keep the screen on.

    GTK may only be called from the main thread, so start() and stop() just keep track of who
    is active, and an idle task brings the GTK inhibition in line with it."""

    # Contains an inhibitor once for each start() without a stop(). This is shared between
    # threads, so only use it with the lock.
    _active: "list[SuspendInhibitor]" = []
    _lock = threading.Lock()

    # The inhibition we hold: GTK wants the same application and cookie back to end it, and a
    # cookie of 0 means that there is none. Only used on the main thread, so without the lock.
    _app: "LutrisApplication | None" = None
    _cookie = 0
    # The flags we last asked for; none are set if nothing should be inhibited
    _requested_flags = Gtk.ApplicationInhibitFlags(0)

    def __init__(self, reason: str, keep_screen_on: bool = False) -> None:
        self.reason = reason
        self.flags = Gtk.ApplicationInhibitFlags.SUSPEND
        if keep_screen_on:
            self.flags |= Gtk.ApplicationInhibitFlags.IDLE

    @contextmanager
    def inhibit(self) -> Iterator[None]:
        """Prevents suspending for the duration of the context; callable from any thread."""
        self.start()
        try:
            yield
        finally:
            self.stop()

    def start(self) -> None:
        """Prevent suspending until stop() is called as often as this; callable from any thread."""
        with self._lock:
            self._active.append(self)
        schedule_at_idle(SuspendInhibitor._update)

    def stop(self) -> None:
        """Undo one call of start(); callable from any thread."""
        with self._lock:
            self._active.remove(self)
        schedule_at_idle(SuspendInhibitor._update)

    @staticmethod
    def _update() -> None:
        """Start, replace or end the GTK inhibition as needed; runs on the main thread."""
        shared = SuspendInhibitor
        # Look at what is active now, not when this was scheduled: another download may have
        # started or ended since. That also makes it harmless to run this too often.
        with shared._lock:
            active = list(shared._active)

        flags = Gtk.ApplicationInhibitFlags(0)
        for inhibitor in active:
            flags |= inhibitor.flags
        # Don't replace the inhibition just to update the reason: KDE needs some seconds to apply
        # a new one, and the screen could turn off in a game because a download is done.
        if flags == shared._requested_flags:
            return

        app: "LutrisApplication | None" = Gio.Application.get_default()
        if flags and not app:
            # Without the Lutris application, as in the tests, there is nothing to inhibit with
            return

        # End the old inhibition first, since KDE would drop the new one otherwise
        if shared._cookie and shared._app:
            shared._app.uninhibit(shared._cookie)
        shared._app = None
        shared._cookie = 0
        shared._requested_flags = flags

        if flags and app:
            # Name each reason once, however many downloads are running
            reason = ", ".join(dict.fromkeys(inhibitor.reason for inhibitor in active))
            # GTK returns 0 if the platform can't inhibit suspending.
            shared._cookie = app.inhibit(app.window, flags, reason)
            shared._app = app
            if not shared._cookie:
                logger.warning("Unable to prevent the computer from suspending: %s", reason)
