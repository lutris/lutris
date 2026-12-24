"""Misc widgets used in the GUI."""

# Standard Library
import os
import shlex
import urllib.parse
from gettext import gettext as _

# Third Party Libraries
from gi.repository import Gio, GLib, GObject, Gtk, Pango

from lutris.gui.widgets.utils import get_widget_children, open_uri

# Lutris Modules
from lutris.util import system
from lutris.util.linux import LINUX_SYSTEM

# MyPy does not like GTK's notion of multiple inheritancs, but
# we don't control this, so we'll suppress type checking.


class KeyValueDropDown(Gtk.DropDown):
    """A Gtk.DropDown that maps display labels to string IDs.

    Replaces Gtk.ComboBox + Gtk.ListStore(str, str) + CellRendererText pattern.
    Supports get_active_id()/set_active_id() for compatibility with existing code."""

    __gsignals__ = {
        "changed": (GObject.SIGNAL_RUN_FIRST, None, ()),
    }

    def __init__(self, **kwargs) -> None:
        self._ids: list[str] = []
        self._string_list = Gtk.StringList()
        super().__init__(model=self._string_list, **kwargs)
        self.connect("notify::selected", self._on_selected_changed)

    def append(self, item_id: str, label: str) -> None:
        self._ids.append(item_id)
        self._string_list.append(label)

    def clear(self) -> None:
        self._ids.clear()
        self._string_list.splice(0, self._string_list.get_n_items(), [])

    def get_active_id(self) -> str | None:
        pos = self.get_selected()
        if pos == Gtk.INVALID_LIST_POSITION or pos >= len(self._ids):
            return None
        return self._ids[pos]

    def set_active_id(self, item_id: str | None) -> bool:
        if item_id is None:
            self.set_selected(Gtk.INVALID_LIST_POSITION)
            return True
        try:
            pos = self._ids.index(item_id)
        except ValueError:
            return False
        self.set_selected(pos)
        return True

    def get_active_label(self) -> str | None:
        pos = self.get_selected()
        if pos == Gtk.INVALID_LIST_POSITION:
            return None
        item = self._string_list.get_string(pos)
        return item

    def _on_selected_changed(self, *_args):
        self.emit("changed")


class SlugEntry(Gtk.Entry, Gtk.Editable):  # type:ignore[misc]
    def do_insert_text(self, new_text, length, position):
        """Filter inserted characters to only accept alphanumeric and dashes"""
        new_text = "".join([c for c in new_text if c.isalnum() or c == "-"]).lower()
        length = len(new_text)
        self.get_buffer().insert_text(position, new_text, length)
        return position + length


class NumberEntry(Gtk.Entry, Gtk.Editable):  # type:ignore[misc]
    def do_insert_text(self, new_text, length, position):
        """Filter inserted characters to only accept numbers"""
        new_text = "".join([c for c in new_text if c.isnumeric()])
        if new_text:
            self.get_buffer().insert_text(position, new_text, length)
            return position + length
        return position


class FileChooserEntry(Gtk.Box):  # type:ignore[misc]
    """Editable entry with a file picker button"""

    max_completion_items = 15  # Maximum number of items to display in the autocompletion dropdown.

    __gsignals__ = {
        "changed": (GObject.SIGNAL_RUN_FIRST, None, ()),
    }

    def __init__(
        self,
        title=_("Select file"),
        action=Gtk.FileChooserAction.OPEN,
        text=None,
        default_path=None,
        warn_if_non_empty=False,
        warn_if_non_writable_parent=False,
        warn_if_ntfs=False,
        activates_default=False,
        shell_quoting=False,
    ):  # pylint: disable=too-many-arguments
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.title = title
        self.action = action
        self.warn_if_non_empty = warn_if_non_empty
        self.warn_if_non_writable_parent = warn_if_non_writable_parent
        self.warn_if_ntfs = warn_if_ntfs
        self.shell_quoting = shell_quoting

        self.path_completion = Gtk.ListStore(str)

        self.entry = Gtk.Entry()
        # Gtk.EntryCompletion is deprecated in GTK 4 (the replacement
        # Gtk.SuggestionEntry hasn't landed yet — see GTK4-MIGRATION.md);
        # use it as-is until then. The model is updated as the user types
        # in on_entry_changed -> update_completion().
        self._completion = Gtk.EntryCompletion()
        self._completion.set_model(self.path_completion)
        self._completion.set_text_column(0)
        self.entry.set_completion(self._completion)

        self.set_text(text)  # do before set up signal handlers
        self.original_text = self.get_text()
        self.default_path = os.path.expanduser(default_path) if default_path else self.get_path()

        self.entry.set_activates_default(activates_default)
        self.entry.connect("changed", self.on_entry_changed)
        self.entry.connect("activate", self.on_activate)

        focus_controller = Gtk.EventControllerFocus()
        focus_controller.connect("leave", self.on_focus_out)
        self.entry.add_controller(focus_controller)

        browse_button = Gtk.Button.new_from_icon_name("view-more-horizontal-symbolic")
        if action == Gtk.FileChooserAction.SELECT_FOLDER:
            browse_button.set_tooltip_text(_("Select a folder"))
        else:
            browse_button.set_tooltip_text(_("Select a file"))
        browse_button.add_css_class("circular")
        browse_button.connect("clicked", self.on_browse_clicked)

        self.open_button = Gtk.Button.new_from_icon_name("folder-symbolic")
        self.open_button.set_tooltip_text(_("Open in file browser"))
        self.open_button.add_css_class("circular")
        self.open_button.connect("clicked", self.on_open_clicked)
        self.open_button.set_sensitive(bool(self.get_open_directory()))

        box = Gtk.Box(spacing=6)
        self.entry.set_hexpand(True)
        box.append(self.entry)
        box.append(browse_button)
        box.append(self.open_button)
        self.append(box)

    def set_text(self, text):
        if self.shell_quoting and text:
            try:
                command_array = shlex.split(self.get_text())
            except ValueError:
                command_array = None  # split can fail due to imbalanced quoted

            if command_array:
                expanded = os.path.expanduser(command_array[0])
                command_array[0] = expanded
                rejoined = shlex.join(command_array)
                self.original_text = rejoined
                self.entry.set_text(rejoined)
                return

        expanded = os.path.expanduser(text) if text else ""
        self.original_text = expanded
        self.entry.set_text(expanded)

    def set_path(self, path):
        if self.shell_quoting:
            try:
                command_array = shlex.split(self.get_text())
            except ValueError:
                command_array = None  # split can fail due to imbalanced quoted

            if command_array:
                command_array[0] = os.path.expanduser(path) if path else ""
                rejoined = shlex.join(command_array)
                self.original_text = rejoined
                self.entry.set_text(rejoined)
                return

        expanded = os.path.expanduser(path) if path else ""
        self.original_text = expanded
        self.entry.set_text(expanded)

    def get_text(self):
        """Return the entry's text. If shell_quoting is one, this is actually a command
        line (with argument quoting) and not a simple path."""
        return self.entry.get_text()

    def get_path(self):
        """Returns the path in the entry; if shell_quoting is set, this extracts
        the command from the text and returns only that."""
        text = self.get_text()
        if self.shell_quoting:
            try:
                command_array = shlex.split(text)
                return command_array[0] if command_array else ""
            except ValueError:
                pass

        return text

    def get_default_folder(self):
        """Return the default folder for the file picker"""
        default_path = self.get_path() or self.default_path or ""
        if not default_path or not system.path_exists(default_path):
            current_entry = self.get_text()
            if system.path_exists(current_entry):
                default_path = current_entry
        if not os.path.isdir(default_path):
            default_path = os.path.dirname(default_path)
        return os.path.expanduser(default_path or "~")

    def on_browse_clicked(self, _widget):
        """Browse button click callback"""
        dialog = Gtk.FileDialog()
        dialog.set_title(self.title)
        default_folder = self.get_default_folder()
        if default_folder:
            dialog.set_initial_folder(Gio.File.new_for_path(default_folder))

        parent = self.get_root()
        is_folder = self.action == Gtk.FileChooserAction.SELECT_FOLDER

        def on_finish(_dialog, async_result):
            try:
                if is_folder:
                    gfile = _dialog.select_folder_finish(async_result)
                else:
                    gfile = _dialog.open_finish(async_result)
            except GLib.Error:
                return

            target_path = gfile.get_path()
            if target_path and self.shell_quoting:
                try:
                    command_array = shlex.split(self.entry.get_text())
                    text = shlex.join([target_path] + command_array[1:])
                except ValueError:
                    text = shlex.join([target_path])
            else:
                text = target_path

            self.original_text = text
            self.entry.set_text(text)

        if is_folder:
            dialog.select_folder(parent, None, on_finish)
        else:
            dialog.open(parent, None, on_finish)

    def on_open_clicked(self, _widget):
        path = self.get_open_directory()

        if path:
            open_uri(path)

    def get_open_directory(self):
        path = self.get_path()

        while path and not os.path.isdir(path):
            path = os.path.dirname(path)

        return path

    def on_entry_changed(self, widget):
        """Entry changed callback"""
        self.clear_warnings()

        # If the user isn't editing this entry, we'll apply updates
        # immediately upon any change

        if not self.entry.has_focus():
            if self.normalize_path():
                # We changed the text on commit, so we return here to avoid a double changed signal
                return

        text = self.get_text()
        path = self.get_path()
        self.original_text = text

        if self.warn_if_ntfs and LINUX_SYSTEM.get_fs_type_for_path(path) == "ntfs":
            ntfs_box = Gtk.Box(spacing=6)
            warning_image = Gtk.Image()
            warning_image.set_from_icon_name("dialog-warning")
            warning_image.set_icon_size(Gtk.IconSize.LARGE)
            ntfs_box.append(warning_image)
            ntfs_label = Gtk.Label()
            ntfs_label.set_markup(
                _(
                    "<b>Warning!</b> The selected path is located on a drive formatted by Windows.\n"
                    "Games and programs installed on Windows drives <b>don't work</b>."
                )
            )
            ntfs_box.append(ntfs_label)
            ntfs_box.set_margin_bottom(10)
            self.append(ntfs_box)
        if self.warn_if_non_empty and os.path.exists(path) and os.listdir(path):
            non_empty_label = Gtk.Label()
            non_empty_label.set_markup(
                _("<b>Warning!</b> The selected path contains files. Installation will not work properly.")
            )
            non_empty_label.set_margin_bottom(10)
            self.append(non_empty_label)
        if self.warn_if_non_writable_parent:
            parent = system.get_existing_parent(path)
            if parent is not None and not os.access(parent, os.W_OK):
                non_writable_destination_label = Gtk.Label()
                non_writable_destination_label.set_markup(
                    _("<b>Warning</b> The destination folder is not writable by the current user.")
                )
                non_writable_destination_label.set_margin_bottom(10)
                self.append(non_writable_destination_label)

        self.open_button.set_sensitive(bool(self.get_open_directory()))

        self.emit("changed")

    def on_activate(self, _widget):
        self.normalize_path()
        self.detect_changes()

    def on_focus_out(self, _widget):
        self.normalize_path()
        self.detect_changes()

    def detect_changes(self):
        """Detects if the text has changed and updates self.original_text and fires
        the changed signal. Lame, but Gtk.Entry does not always fire its
        changed event when edited!"""
        new_text = self.get_text()
        if self.original_text != new_text:
            self.original_text = new_text
            self.emit("changed")
        return False  # used as idle function

    def normalize_path(self):
        original_path = self.get_path()
        path = original_path.strip("\r\n")

        if path.startswith("file:///"):
            path = urllib.parse.unquote(path[len("file://") :])

        path = os.path.expanduser(path)

        self.update_completion(path)

        if path != original_path:
            self.set_path(path)
            return True

        return False

    def update_completion(self, current_path):
        """Update the auto-completion widget with the current path"""
        self.path_completion.clear()

        if not os.path.exists(current_path):
            current_path, filefilter = os.path.split(current_path)
        else:
            filefilter = None

        if os.path.isdir(current_path):
            index = 0
            for filename in sorted(os.listdir(current_path)):
                if filename.startswith("."):
                    continue
                if filefilter is not None and not filename.startswith(filefilter):
                    continue
                self.path_completion.append([os.path.join(current_path, filename)])
                index += 1
                if index > self.max_completion_items:
                    break

    def clear_warnings(self):
        """Delete all the warning labels from the container"""
        for child in get_widget_children(self)[1:]:
            self.remove(child)


class Label(Gtk.Label):
    """Standardised label for config vboxes."""

    def __init__(self, message=None, width_request=230, max_width_chars=22):
        """Custom init of label."""
        super().__init__(label=message)
        self.set_wrap(True)
        self.set_max_width_chars(max_width_chars)
        self.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.set_size_request(width_request, -1)
        self.set_xalign(0)
        self.set_justify(Gtk.Justification.LEFT)


class WindowTitle(Gtk.Box):
    """A title + subtitle widget for use in a HeaderBar, replacing Adw.WindowTitle."""

    def __init__(self, title="", subtitle=""):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self._title_label = Gtk.Label(label=title, css_classes=["title"])
        self._subtitle_label = Gtk.Label(label=subtitle, css_classes=["subtitle"])
        self._subtitle_label.set_visible(bool(subtitle))
        self.append(self._title_label)
        self.append(self._subtitle_label)

    def set_subtitle(self, subtitle):
        self._subtitle_label.set_label(subtitle)
        self._subtitle_label.set_visible(bool(subtitle))


class EditableGrid(Gtk.Box):
    """A small editable table of free-text columns. Each row shows one
    Gtk.Entry per column plus a per-row delete button; an Add button at
    the bottom appends an empty row. Emits 'changed' on any edit, add,
    or delete; get_data() returns the current contents as
    list[list[str]] with whitespace stripped."""

    __gsignals__ = {"changed": (GObject.SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, data, columns) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add_css_class("editable-grid")
        self.columns = columns
        self._rows: list[list[Gtk.Entry]] = []

        # Each column's header and entries share a size group. Expanding
        # widgets split the spare width equally on top of their natural widths,
        # so without this a long heading gets a wider column than its entries
        # and the headers drift out of line. The delete buttons get a group too,
        # shared with a spacer at the end of the header.
        self._column_size_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _column in columns]
        self._button_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        # Column headers above the rows. The start/end margins line up
        # with the row content's padding so headers sit over their entries.
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.set_margin_start(6)
        header.set_margin_end(6)
        for title, size_group in zip(columns, self._column_size_groups):
            label = Gtk.Label(label=title, xalign=0)
            label.set_hexpand(True)
            label.add_css_class("heading")
            size_group.add_widget(label)
            header.append(label)
        spacer = Gtk.Box()
        self._button_size_group.add_widget(spacer)
        header.append(spacer)
        self.append(header)

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._listbox.set_show_separators(True)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_size_request(-1, 209)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.set_child(self._listbox)

        # Frame gives the rows a visible border, especially when the grid
        # is empty (otherwise it looks like a void gap above the Add button).
        frame = Gtk.Frame()
        frame.set_child(scrolled)
        self.append(frame)

        for item in data:
            self._append_row([str(value) for value in item], emit=False)

        self.add_button = Gtk.Button(label=_("Add"))
        self.add_button.set_size_request(80, -1)
        self.add_button.connect("clicked", self._on_add_clicked)

        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        button_box.set_halign(Gtk.Align.END)
        button_box.append(self.add_button)
        self.append(button_box)

    def _append_row(self, values: list[str], emit: bool = True) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_top(2)
        box.set_margin_bottom(2)
        box.set_margin_start(6)
        box.set_margin_end(6)

        entries: list[Gtk.Entry] = []
        for i in range(len(self.columns)):
            entry = Gtk.Entry()
            entry.set_text(values[i] if i < len(values) else "")
            entry.set_hexpand(True)
            self._column_size_groups[i].add_widget(entry)
            entry.connect("changed", lambda _entry: self.emit("changed"))
            box.append(entry)
            entries.append(entry)

        delete_button = Gtk.Button.new_from_icon_name("list-remove-symbolic")
        delete_button.add_css_class("reset-button")
        delete_button.set_valign(Gtk.Align.CENTER)
        delete_button.set_halign(Gtk.Align.CENTER)
        delete_button.set_has_frame(False)
        delete_button.set_tooltip_text(_("Remove this row"))
        delete_button.connect("clicked", lambda _b: self._remove_row(row, entries, delete_button))
        self._button_size_group.add_widget(delete_button)
        box.append(delete_button)

        row.set_child(box)
        self._listbox.append(row)
        self._rows.append(entries)
        if emit:
            self.emit("changed")
        return row

    def _remove_row(self, row: Gtk.ListBoxRow, entries: list[Gtk.Entry], delete_button: Gtk.Button) -> None:
        # A removed row may linger until collected; keep its widths out of the columns.
        for entry, size_group in zip(entries, self._column_size_groups):
            size_group.remove_widget(entry)
        self._button_size_group.remove_widget(delete_button)
        self._listbox.remove(row)
        self._rows.remove(entries)
        self.emit("changed")

    def _on_add_clicked(self, _button: Gtk.Button) -> None:
        self._append_row([""] * len(self.columns))
        # Focus the new row's first entry so the user can type straight in.
        if self._rows:
            self._rows[-1][0].grab_focus()

    def get_data(self) -> list[list[str]]:  # pylint: disable=arguments-differ
        return [[entry.get_text().strip() for entry in entries] for entries in self._rows]
