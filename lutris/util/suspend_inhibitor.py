"""Keeps the computer awake while Lutris is busy with unattended work"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from gi.repository import Gio, Gtk

from lutris.util.jobs import schedule_at_idle
from lutris.util.log import logger


class SuspendInhibitor:
    """Prevents the computer from suspending while at least one thread is inside
    the inhibit() context. The screen can still blank or lock.

    GTK may only be called from the main thread, so entering and leaving the
    context just adjusts a counter, and an idle task brings the GTK inhibition
    in line with it."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self._lock = threading.Lock()
        self._active_count = 0
        self._app: Gtk.Application | None = None
        self._cookie = 0

    @contextmanager
    def inhibit(self) -> Iterator[None]:
        """Prevents suspending for the duration of the context; callable from any thread."""
        self._adjust(1)
        try:
            yield
        finally:
            self._adjust(-1)

    def _adjust(self, change: int) -> None:
        with self._lock:
            was_active = self._active_count > 0
            self._active_count += change
            is_active = self._active_count > 0
        if was_active != is_active:
            schedule_at_idle(self._update)

    def _update(self) -> None:
        with self._lock:
            is_active = self._active_count > 0

        if is_active and not self._cookie:
            app = Gio.Application.get_default()
            if not isinstance(app, Gtk.Application):
                return
            # GTK returns 0 if the platform can't inhibit suspending.
            self._cookie = app.inhibit(app.get_active_window(), Gtk.ApplicationInhibitFlags.SUSPEND, self.reason)
            if self._cookie:
                self._app = app
            else:
                logger.warning("Unable to prevent the computer from suspending: %s", self.reason)
        elif not is_active and self._cookie and self._app:
            self._app.uninhibit(self._cookie)
            self._app = None
            self._cookie = 0
