from typing import Any

# Third Party Libraries
from gi.repository import Gtk


class LogTextView(Gtk.TextView):
    # pylint: disable=no-member

    def __init__(
        self, buffer: Gtk.TextBuffer | None = None, autoscroll: bool = True, wrap_mode: Gtk.WrapMode = Gtk.WrapMode.CHAR
    ):
        super().__init__()

        if buffer:
            self.set_buffer(buffer)
        self.set_editable(False)
        self.set_cursor_visible(False)
        self.set_monospace(True)
        self.set_left_margin(10)
        self.set_wrap_mode(wrap_mode)
        self.add_css_class("lutris-logview")

        self.mark = self.create_new_mark(self.props.buffer.get_start_iter())

        # We stay scrolled to the bottom as text is added, unless the user scrolls up;
        # scrolling back down to the bottom resumes this.
        self._is_at_bottom = True
        self._autoscroll_adjustment: Gtk.Adjustment | None = None
        self._autoscroll_handler_ids: list[int] = []
        if autoscroll:
            # A ScrolledWindow replaces the adjustment the TextView starts with, so we
            # must follow it to whichever adjustment is current.
            self.connect("notify::vadjustment", self._on_vadjustment_notify)
            self._connect_autoscroll_adjustment()

    def _on_vadjustment_notify(self, *_args: Any) -> None:
        self._connect_autoscroll_adjustment()

    def _connect_autoscroll_adjustment(self) -> None:
        adjustment = self.get_vadjustment()
        if adjustment is self._autoscroll_adjustment:
            return

        if self._autoscroll_adjustment:
            for handler_id in self._autoscroll_handler_ids:
                self._autoscroll_adjustment.disconnect(handler_id)
        self._autoscroll_handler_ids = []
        self._autoscroll_adjustment = adjustment

        if adjustment:
            self._autoscroll_handler_ids = [
                adjustment.connect("changed", self._on_adjustment_changed),
                adjustment.connect("value-changed", self._on_adjustment_value_changed),
            ]

    def _on_adjustment_changed(self, adjustment: Gtk.Adjustment) -> None:
        """Called when the text or the view's size changes; this keeps us at the
        bottom if we were there before."""
        if self._is_at_bottom:
            adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())

    def _on_adjustment_value_changed(self, adjustment: Gtk.Adjustment) -> None:
        """Called when the view scrolls, whether the user or we did it; this records
        whether we are at the bottom, so we know whether to stay there."""
        bottom = adjustment.get_upper() - adjustment.get_page_size()
        self._is_at_bottom = adjustment.get_value() >= bottom - 1

    def create_new_mark(self, buffer_iter: Gtk.TextIter) -> Gtk.TextMark:
        return self.props.buffer.create_mark(None, buffer_iter, True)

    def reset_search(self) -> None:
        self.props.buffer.delete_mark(self.mark)
        self.mark = self.create_new_mark(self.props.buffer.get_start_iter())
        self.props.buffer.place_cursor(self.props.buffer.get_iter_at_mark(self.mark))

    def find_first(self, searched_entry: Gtk.SearchEntry) -> None:
        self.reset_search()
        self.find_next(searched_entry)

    def find_next(self, searched_entry: Gtk.SearchEntry) -> None:
        buffer_iter = self.props.buffer.get_iter_at_mark(self.mark)
        next_occurence = buffer_iter.forward_search(
            searched_entry.get_text(), Gtk.TextSearchFlags.CASE_INSENSITIVE, None
        )

        # Found nothing try from the beginning
        if next_occurence is None:
            next_occurence = self.props.buffer.get_start_iter().forward_search(
                searched_entry.get_text(), Gtk.TextSearchFlags.CASE_INSENSITIVE, None
            )

        # Highlight if result
        if next_occurence is not None:
            self.highlight(next_occurence[0], next_occurence[1])
            self.props.buffer.delete_mark(self.mark)
            self.mark = self.create_new_mark(next_occurence[1])

    def find_previous(self, searched_entry: Gtk.SearchEntry) -> None:
        # First go to the beginning of searched_entry string
        buffer_iter = self.props.buffer.get_iter_at_mark(self.mark)
        buffer_iter.backward_chars(len(searched_entry.get_text()))

        previous_occurence = buffer_iter.backward_search(
            searched_entry.get_text(), Gtk.TextSearchFlags.CASE_INSENSITIVE, None
        )

        # Found nothing ? Try from the end
        if previous_occurence is None:
            previous_occurence = self.props.buffer.get_end_iter().backward_search(
                searched_entry.get_text(), Gtk.TextSearchFlags.CASE_INSENSITIVE, None
            )

        # Highlight if result
        if previous_occurence is not None:
            self.highlight(previous_occurence[0], previous_occurence[1])
            self.props.buffer.delete_mark(self.mark)
            self.mark = self.create_new_mark(previous_occurence[1])

    def highlight(self, range_start: Gtk.TextIter, range_end: Gtk.TextIter) -> None:
        self.props.buffer.select_range(range_start, range_end)
        # Focus
        self.scroll_mark_onscreen(self.mark)
