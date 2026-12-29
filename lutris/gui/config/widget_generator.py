"""Widget generators and their signal handlers"""

import os
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from gettext import gettext as _
from inspect import Parameter, signature
from typing import TYPE_CHECKING, Any

from gi.repository import Gio, GLib, Gtk  # type: ignore

from lutris.config import LutrisConfig
from lutris.gui.widgets import NotificationSource
from lutris.gui.widgets.common import EditableGrid, FileChooserEntry, KeyValueDropDown, Label
from lutris.gui.widgets.searchable_entrybox import SearchableEntrybox
from lutris.gui.widgets.utils import get_widget_children
from lutris.util.log import logger
from lutris.util.strings import gtk_safe

if TYPE_CHECKING:
    from lutris.gui.config.boxes import ConfigBox

# Dropdown ID for the 'Custom' choice of a choice_with_entry; can't collide with a real choice value
CUSTOM_CHOICE_ID = "\0custom"

# Key used to determine if a mapping option should also have a "Notes" column
NOTES_OPTION_KEY = "notes_option"
# Key used to give the columns of a mapping option their own titles
MAPPING_COLUMNS_KEY = "mapping_columns"


class WidgetGenerator(ABC):
    """This class generates widgets for an options page. It even adds the widgets
    to a 'wrapper' you can supply and, if required, that wrapper goes into a container
    which also contains message boxes for errors and warnings.

    The specific inner widgets are generated according to an option dict.

    The generator also accumulates and tracks the wrappers and containers for future use,
    and can update their state via a call to update_widgets(). When doing this, various callables
    in the option dicts can be re-evaluated; you provide a set of 'callback_args' and 'callback_kwargs'
    that are passed along to these callbacks. These callbacks also take the identifier of the
    option, from the 'option' key of the option dict.

    'changed' is a NotificationSource for whenever the generated widget changes a value;
    the same 'changed' NotificationSource is shared by all the widgets this generator generates.

    You can only create new containers, not discard old ones, but you *can* regenerate the widget
    inside the wrapper as a way to force it to update.
    """

    GeneratorFunction = Callable[[dict[str, Any], Any, Any], Gtk.Widget]

    def __init__(
        self, parent: "ConfigBox", widget_container: Gtk.Box | None = None, *callback_args, **callback_kwargs
    ) -> None:
        self.parent = parent
        self.widget_container: Gtk.Box = widget_container or parent
        self.callback_args = callback_args
        self.callback_kwargs = callback_kwargs
        self.changed = NotificationSource()  # takes option_key, new_value
        self.changed.register(self.on_changed, priority=1000)
        self._default_directory: str | None = None
        self._current_parent: Gtk.Box | None = None
        self._current_section: str | None = None

        # These are outputs set by generate_widget() or generate_container()
        # and they are reset on each call.
        self.wrapper: Gtk.Box | None = None
        self.default_value = None
        self.tooltip_default: str | None = None
        self.options: dict[str, dict[str, Any]] = {}
        self.option_widget: Gtk.Widget | None = None
        self.option_container: Gtk.Widget | None = None
        self.warning_messages: list[Gtk.Widget] = []

        # These accumulate results across all widgets
        self.wrappers: dict[str, Gtk.Box] = {}
        self.section_frames: list[SectionFrame] = []
        self.option_containers: dict[str, Gtk.Widget] = {}

        self._generators: dict[str, WidgetGenerator.GeneratorFunction] = {
            "label": self._generate_label,
            "string": self._generate_string,
            "bool": self._generate_bool,
            "range": self._generate_range,
            "choice": self._generate_choice,
            "choice_with_entry": self._generate_choice_with_entry,
            "choice_with_search": self._generate_choice_with_search,
            "file": self._generate_file,
            "multiple_file": self._generate_multiple_file,
            "directory": self._generate_directory,
            "mapping": self._generate_mapping,
            "command_line": self._generate_command_line,
        }

    def on_changed(self, option_key: str, new_value: Any) -> None:
        """Called when any value is changed; this is called later than ordinary
        handlers for the 'changed' notification, and by default just updates the
        widgets."""
        self.update_widgets()

    @property
    def default_directory(self) -> str:
        """This is the directory selected by default by file and directory choosers."""
        if not self._default_directory:
            lutris_config = LutrisConfig()
            self._default_directory = lutris_config.system_config.get("game_path") or os.path.expanduser("~")
        return self._default_directory

    @default_directory.setter
    def default_directory(self, new_dir: str) -> None:
        self._default_directory = new_dir

    # Widget Construction

    def add_container(self, option: dict[str, Any], wrapper: Gtk.Box | None = None) -> Gtk.Widget | None:
        """Generates the option's widget, wrapper and container, and adds the container to the parent;
        if the option uses 'section', then the container is actually placed inside a SectionFrame,
        or in the previous frame if it is for the same section."""
        option_container = self.generate_container(option, wrapper)

        if option_container and self.widget_container:
            # Switch to new section if required
            if not self._current_parent:
                self._current_parent = self.widget_container

            if option.get("section") != self._current_section:
                self._current_section = option.get("section")
                if self._current_section:
                    frame = SectionFrame(self._current_section)
                    self.section_frames.append(frame)
                    self._current_parent = frame.vbox
                    self.widget_container.append(frame)
                else:
                    self._current_parent = self.widget_container

            self._current_parent.append(option_container)
        return option_container

    def generate_container(self, option: dict[str, Any], wrapper: Gtk.Box | None = None) -> Gtk.Widget | None:
        """Creates the widget, wrapper, and container; this returns the container
        (or the wrapper if there's no container)."""
        option_widget = self.generate_widget(option, wrapper)
        if option_widget and self.wrapper:
            option_key = option["option"]
            option_container = self.create_option_container(option, self.wrapper)
            self.option_containers[option_key] = option_container
            pass  # Widgets are visible by default in GTK 4

            option_container.lutris_option_key = option_key  # type:ignore[attr-defined]
            option_container.lutris_option_label = option["label"]  # type:ignore[attr-defined]
            option_container.lutris_option_helptext = option.get("help") or ""  # type:ignore[attr-defined]

            # Mark advanced option containers, to be hidden by checking for this
            option_container.lutris_advanced = bool(option.get("advanced"))  # type:ignore[attr-defined]
            option_container.lutris_option = option  # type:ignore[attr-defined]

            self.option_container = option_container
            return option_container
        else:
            return None

    def generate_widget(self, option: dict[str, Any], wrapper: Gtk.Box | None = None) -> Gtk.Widget | None:
        """This creates a wrapper box and a label and widget within it according to the options dict
        given. The option widget itself, is returned, but this method also sets attributes on the
        generator. You get 'wrapper', 'default_value', 'tooltip_default' and 'option_widget' which restates
        the return value. This returns None if the entire option should be omitted."""
        option_key = option["option"]
        option_type = option["type"]
        default = self.get_default(option)
        value = self.get_setting(option_key, default)

        self.default_value = default
        self.tooltip_default = None
        self.option_widget = None
        self.option_container = None
        self.warning_messages.clear()
        self.wrappers.pop(option_key, None)

        # Record the options themselves before anything is generated
        self.options[option_key] = option

        if wrapper:
            # Destroy and recreate option widget
            for child in get_widget_children(wrapper):
                child.unparent()
            self.wrapper = wrapper
        else:
            self.wrapper = self.create_wrapper_box(option, value, default)

            if not self.wrapper:
                return None

        func = self._generators.get(option_type)

        if func:
            option_widget = func(option, value, default)
        else:
            raise ValueError("Unknown widget type %s" % option_type)

        self.wrappers[option_key] = self.wrapper
        self.option_widget = option_widget
        self.tooltip_default = self.tooltip_default or (default if isinstance(default, str) else None)

        if option_widget:
            pass  # Widgets are visible by default in GTK 4

        self.configure_wrapper_box(self.wrapper, option, value, default)
        self.configure_warning_messages(option)
        return option_widget

    def configure_wrapper_box(self, wrapper: Gtk.Widget, option: dict[str, Any], value: Any, default: Any) -> None:
        """Configures the wrapper box after it is created; this sets its tooltip, sensitivity, and
        creates warning message boxes."""

        # Attach a tooltip to the wrapper
        tooltip = self.get_tooltip(option, value, default)
        if tooltip:
            wrapper.props.has_tooltip = True
            wrapper.connect("query-tooltip", self.on_query_tooltip, tooltip)

    def get_tooltip(self, option: dict[str, Any], value: Any, default: Any):
        tooltip = option.get("help")
        if self.tooltip_default:
            tooltip = tooltip + "\n\n" if tooltip else ""
            tooltip += _("<b>Default</b>: ") + self.tooltip_default
        return tooltip

    def configure_warning_messages(self, option: dict[str, Any]):
        # Add message boxes under the widget
        if "error" in option:
            self.warning_messages.append(ConfigErrorBox(option["error"]))

        if "warning" in option:
            self.warning_messages.append(ConfigWarningBox(option["warning"]))

    def create_wrapper_box(self, option: dict[str, Any], value: Any, default: Any) -> Gtk.Box | None:
        """This creates the wrapper, which becomes the 'wrapper' attribute and which build_option_widget()
        populates. Returns None if the option is not visible; in that case no widget is generated either."""

        available = self._evaluate_flag_option("available", option)

        if not available:
            # If not available, there's no wrapper, and no widget!
            return None

        return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin_bottom=6)

    def create_option_container(self, option: dict[str, Any], wrapper: Gtk.Widget) -> Gtk.Widget:
        """This creates a wrapper box around the widget wrapper, to support additional controls. The
        base implementation wraps 'wrapper' in a Box with the error and warning widgets; if
        there are none it just returns 'wrapper'."""

        if self.warning_messages:
            option_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            option_container.append(wrapper)

            for widget in self.warning_messages:
                option_container.append(widget)

            return option_container
        else:
            return wrapper

    def build_option_widget(
        self, option: dict[str, Any], widget: Gtk.Widget, no_label: bool = False, expand: bool = True
    ) -> Gtk.Widget:
        """This is called by the generator methods to place their widget into the wrapper, usually with
        a label taken from 'option'.

        The default labeling and placement is suitable for our ConfigBoxes, but we override this to
        get a different layout for PreferencesBox.

        Some generators do their own labelling, and pass True for no_label; this method will
        pack the widget with no label in that case.

        This method returns the widget."""
        if self.wrapper:
            if not no_label and "label" in option:
                label = option["label"]
                label = Label(label)
                self.wrapper.append(label)

            if widget:
                option_size = option.get("size", None)
                if option_size:
                    expand = option_size != "small"

                if expand:
                    widget.set_hexpand(True)
                self.wrapper.append(widget)
        return widget

    # Dynamic Widget Updates

    def update_widgets(self) -> None:
        """Call this to update the visibility, sensitivity and other properties of
        the widgets, wrappers and containers already generated."""

        for option_key, container in self.option_containers.items():
            if hasattr(container, "lutris_option"):
                option = container.lutris_option
                wrapper = self.wrappers[option_key]
                self.update_option_container(option, container, wrapper)

        for frame in self.section_frames:
            visible = frame.has_visible_children()
            frame.set_visible(visible)

    def update_option_container(self, option, container: Gtk.Widget, wrapper: Gtk.Widget):
        """This method updates an option container and its wrapper; this re-evaluates the
        relevant options in case they contain callables and those callables return different
        results."""

        # Update messages in message boxes that support it
        for child in get_widget_children(container):
            if hasattr(child, "update_message"):
                child.update_message(option, self)

        # Hide entire container if the option is not visible
        visible = self.get_visibility(option)
        container.set_visible(visible)

        # Grey out option if condition unmet, or if a second setting is False
        condition: bool = self.get_condition(option)
        wrapper.set_sensitive(condition)

    # Widget factories

    # Label
    def _generate_label(self, option, value, default) -> Gtk.Widget:
        """Generate a simple label."""
        text = option["label"]
        label = Label(text)
        label.set_use_markup(True)
        label.set_halign(Gtk.Align.START)
        label.set_valign(Gtk.Align.CENTER)
        return self.build_option_widget(option, label, no_label=True)

    # Entry
    def _generate_string(self, option, value, default) -> Gtk.Widget:
        """Generate an entry box."""

        def on_changed(entry):
            """Action triggered for entry 'changed' signal."""
            self.changed.fire(option_key, entry.get_text())

        option_key = option["option"]

        entry = Gtk.Entry()
        entry.set_text(value or default or "")
        entry.connect("changed", on_changed)
        return self.build_option_widget(option, entry)

    # Switch
    def _generate_bool(self, option, value, default) -> Gtk.Widget:
        """Generate a switch."""

        def on_notify_active(widget, _gparam):
            """Action for the switch's toggled signal."""
            self.changed.fire(option_key, widget.get_active())

        def to_bool(to_convert):
            """Convert values to booleans in a way that won't decide that
            the string 'False' is True!"""
            if to_convert is None:
                return None
            elif isinstance(to_convert, str):
                text = to_convert.casefold().strip()
                if text == "true":
                    return True
                elif text == "false":
                    return False
                else:
                    return None
            else:
                return bool(to_convert)

        option_key = option["option"]

        active = to_bool(value)
        if active is None:
            active = bool(to_bool(default))

        switch = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
        switch.connect("notify::active", on_notify_active)

        self.tooltip_default = _("Enabled") if to_bool(default) else _("Disabled")
        return self.build_option_widget(option, switch, expand=False)

    # SpinButton
    def _generate_range(self, option, value, default) -> Gtk.Widget:
        """Generate a ranged spin button."""

        def on_changed(widget):
            """Action triggered on spin button 'changed' signal."""
            new_value = widget.get_value_as_int()
            self.changed.fire(option_key, new_value)

        option_key = option["option"]
        min_val = option["min"]
        max_val = option["max"]

        adjustment = Gtk.Adjustment(float(min_val), float(min_val), float(max_val), 1, 0, 0)  # type:ignore[misc]
        spin_button = Gtk.SpinButton()
        spin_button.set_adjustment(adjustment)
        spin_button.set_value(value if value is not None else (default if default is not None else 0))
        spin_button.connect("changed", on_changed)
        return self.build_option_widget(option, spin_button)

    # DropDown
    def _generate_choice(self, option, value, default, has_entry=False) -> Gtk.Widget:
        """Generate a dropdown (drop-down menu)."""

        def expand_dropdown_choices():
            expanded = []
            tooltip_default = None
            valid = []
            has_value = False
            # The following types are supported as dropdown choices
            # list[list[str] where length = 2]
            # list[tuple[str, str]]
            # tuple[tuple[str, str]]
            # list[str]
            # Mapping[str, str]
            choice_iterable = None
            if isinstance(choices, Mapping):
                choice_iterable = choices.items()
            if not choice_iterable:
                if isinstance(choices, (list, tuple)):
                    if not choices:
                        # Async choices are empty until they are loaded, see below
                        choice_iterable = []
                    elif isinstance(choices[0], str):
                        choice_iterable = zip(choices, choices)
                    elif isinstance(choices[0], (list, tuple)) and len(choices[0]) == 2:
                        choice_iterable = choices
            if choice_iterable is None:
                raise ValueError(
                    "Choice entries must be list of strings, list of tuple of strings or a dict of strings\n"
                    "Type is %s" % type(choices)
                )

            for choice_ui, choice_value in choice_iterable:
                if choice_value == value:
                    has_value = True
                if choice_value == default:
                    tooltip_default = choice_ui
                    choice_ui = _("%s (default)") % tooltip_default
                valid.append(choice_value)
                expanded.append((choice_ui, choice_value))
            if not has_value and value:
                expanded.insert(0, (value, value))
            elif has_entry and not value and "" not in valid:
                # Gtk.DropDown always selects something, so offer an explicit choice for no value
                expanded.insert(0, (_("None"), ""))
            return expanded, tooltip_default, valid

        def populate_dropdown():
            nonlocal valid_choices
            expanded, tooltip_default, valid_choices = expand_dropdown_choices()
            dropdown.clear()
            for label, item_id in expanded:
                dropdown.append(item_id, label)
            if has_entry:
                # Custom values are entered in the entry, shown only when this is selected
                dropdown.append(CUSTOM_CHOICE_ID, _("Custom"))

            if tooltip_default:
                self.tooltip_default = str(tooltip_default)

        def select_value(selected_value):
            """Select the choice for a value; with an entry, values not in the dropdown go to 'Custom'."""
            if not dropdown.set_active_id(selected_value) and has_entry:
                dropdown.set_active_id(CUSTOM_CHOICE_ID)
                entry.set_text(selected_value)
            if has_entry:
                entry.set_visible(dropdown.get_active_id() == CUSTOM_CHOICE_ID)

        def get_selected_value():
            option_value = dropdown.get_active_id()
            if option_value == CUSTOM_CHOICE_ID:
                return entry.get_text()
            return option_value

        def on_dropdown_change(_widget):
            """Action triggered on dropdown 'changed' signal."""
            if has_entry:
                is_custom = dropdown.get_active_id() == CUSTOM_CHOICE_ID
                entry.set_visible(is_custom)
                if is_custom:
                    entry.grab_focus()
            self.changed.fire(option_key, get_selected_value())

        def on_entry_change(_widget):
            """Action triggered on entry text change for choice_with_entry."""
            self.changed.fire(option_key, entry.get_text())

        option_key = option["option"]
        choices_src = option.get("choices")  # raw value before evaluation, for reload hook
        choices = self._evaluate_option("choices", None, option)

        dropdown = KeyValueDropDown()
        dropdown.set_size_request(240, -1)
        dropdown.set_valign(Gtk.Align.CENTER)
        entry = Gtk.Entry()
        entry.set_hexpand(True)
        valid_choices = []
        populate_dropdown()

        select_value(value or "")
        if not dropdown.get_active_id() and not has_entry:
            dropdown.set_active_id(default)

        dropdown_changed_handler = dropdown.connect("changed", on_dropdown_change)

        # With entry ("choice_with_entry" type): wrap dropdown + entry in a box
        if has_entry:
            entry.connect("changed", on_entry_change)

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            box.append(dropdown)
            box.append(entry)
            box.set_valign(Gtk.Align.CENTER)
            widget = box
        else:
            widget = dropdown

        def get_invalidity_error(key: str):
            if not valid_choices:
                return None  # still loading, so we can't tell

            v = self.get_setting(key, self.get_default(option))
            if v in valid_choices:
                return None

            return _("The setting '%s' is no longer available. You should select another choice.") % v

        if not has_entry and value not in valid_choices:
            self.warning_messages.append(ConfigWarningBox(get_invalidity_error))

        # Async choices protocol: if the choices callable has a register_reload_callback attribute,
        # it supports background loading. The callable returns [] immediately when data isn't ready
        # yet and kicks off a background fetch; callers register a callback to be invoked on the
        # UI thread when loading completes, at which point the dropdown is repopulated in place.
        if callable(choices_src) and hasattr(choices_src, "register_reload_callback"):

            def reload_choices():
                nonlocal choices
                selected_value = get_selected_value() or value
                choices = self.evaluate_option_value(choices_src, option=option)
                with dropdown.handler_block(dropdown_changed_handler):
                    populate_dropdown()
                    # The initial selection may have failed, or gone to 'Custom', if the value
                    # wasn't in the empty list; try again now that the choices are populated.
                    if selected_value:
                        select_value(selected_value)
                # Only now we know whether the value is available
                self.update_widgets()

            choices_src.register_reload_callback(reload_choices)

        return self.build_option_widget(option, widget)

    # DropDown with entry
    def _generate_choice_with_entry(self, option, value, default) -> Gtk.Widget:
        return self._generate_choice(option, value, default, has_entry=True)

    # Searchable Entry
    def _generate_choice_with_search(self, option, value, default) -> Gtk.Widget:
        """Generate a searchable combo box"""

        def on_changed(_widget, new_value):
            self.changed.fire(option_key, new_value)

        option_key = option["option"]
        choices_src = option["choices"]
        entrybox = SearchableEntrybox(choices_src, value or default)
        entrybox.connect("changed", on_changed)

        if callable(choices_src) and hasattr(choices_src, "register_reload_callback"):
            choices_src.register_reload_callback(entrybox.repopulate)

        return self.build_option_widget(option, entrybox)

    # FileChooserEntry
    def _generate_file(self, option, value, default, shell_quoting=False) -> Gtk.Widget:
        """Generate a file chooser button to select a file."""

        def on_changed(entry):
            """Action triggered when the field's content changes."""
            text = entry.get_text()
            self.changed.fire(option_key, text)

        option_key = option["option"]
        warn_if_non_writable_parent = bool(option.get("warn_if_non_writable_parent"))

        if not value:
            value = default

        if "default_path" in option:
            lutris_config = LutrisConfig()
            chooser_default_path = lutris_config.system_config.get(option["default_path"])
        else:
            chooser_default_path = self.default_directory

        file_chooser = FileChooserEntry(
            title=_("Select file"),
            action=Gtk.FileChooserAction.OPEN,
            warn_if_non_writable_parent=warn_if_non_writable_parent,
            text=value,
            default_path=chooser_default_path,
            shell_quoting=shell_quoting,
        )

        if value:
            # If path is relative, complete with default directory
            if not os.path.isabs(value):
                value = os.path.expanduser(value)
                if not os.path.isabs(value):
                    value = os.path.join(self.default_directory, value)
            file_chooser.entry.set_text(value)

        file_chooser.set_valign(Gtk.Align.CENTER)
        file_chooser.connect("changed", on_changed)

        return self.build_option_widget(option, file_chooser)

    # FileChooserEntry
    def _generate_command_line(self, option, value, default) -> Gtk.Widget:
        return self._generate_file(option, value, default, shell_quoting=True)

    def _generate_multiple_file(self, option, value, default) -> Gtk.Widget:
        """Generate a multiple file selector."""

        option_key = option["option"]
        label_text = option["label"]
        # entries holds the canonical state: one Gtk.Entry per row, in
        # display order. fire_changed() and the add-files dedupe both
        # read it; add_row() appends to it; on_remove() removes from it.
        entries = []

        def current_files():
            return [e.get_text().strip() for e in entries]

        def fire_changed():
            self.changed.fire(option_key, current_files())

        def add_row(filename: str) -> None:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row_box.set_margin_top(2)
            row_box.set_margin_bottom(2)
            row_box.set_margin_start(6)
            row_box.set_margin_end(6)

            entry = Gtk.Entry()
            entry.set_text(filename)
            entry.set_hexpand(True)
            entry.connect("changed", lambda _e: fire_changed())
            row_box.append(entry)

            delete_button = Gtk.Button.new_from_icon_name("list-remove-symbolic")
            delete_button.add_css_class("reset-button")
            delete_button.set_valign(Gtk.Align.CENTER)
            delete_button.set_halign(Gtk.Align.CENTER)
            delete_button.set_has_frame(False)
            delete_button.set_tooltip_text(_("Remove this file"))

            def on_remove(_button: Gtk.Button) -> None:
                files_listbox.remove(row)
                entries.remove(entry)
                fire_changed()

            delete_button.connect("clicked", on_remove)
            row_box.append(delete_button)

            row.set_child(row_box)
            files_listbox.append(row)
            entries.append(entry)

        def on_add_files_clicked(_widget):
            """Create and run multi-file chooser dialog."""
            dialog = Gtk.FileDialog()
            dialog.set_title(_("Select files"))

            existing = current_files()
            first_file_dir = os.path.dirname(existing[0]) if existing else None
            initial = first_file_dir or self.default_directory
            if initial:
                dialog.set_initial_folder(Gio.File.new_for_path(initial))

            def on_finish(_dialog, async_result):
                try:
                    gfiles = _dialog.open_multiple_finish(async_result)
                except GLib.Error:
                    return
                added_any = False
                for i in range(gfiles.get_n_items()):
                    gfile = gfiles.get_item(i)
                    filename = gfile.get_path()
                    if filename and filename not in current_files():
                        add_row(filename)
                        added_any = True
                if added_any:
                    fire_changed()

            dialog.open_multiple(None, None, on_finish)

        if not value:
            value = default
        if value:
            if isinstance(value, str):
                initial_files = [value]
            else:
                initial_files = list(value)
        else:
            initial_files = []

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.add_css_class("editable-grid")
        header_label = Label(label_text + ":")
        header_label.set_halign(Gtk.Align.START)
        header_label.set_margin_bottom(5)

        files_listbox = Gtk.ListBox()
        files_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        files_listbox.set_show_separators(True)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(130)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_child(files_listbox)

        # Frame gives the listbox a visible border (especially when empty),
        # matching the EditableGrid styling.
        frame = Gtk.Frame()
        frame.set_margin_start(10)
        frame.set_hexpand(True)
        frame.set_vexpand(True)
        frame.set_child(scrolled)

        for filename in initial_files:
            add_row(filename)

        add_button = Gtk.Button(label=_("Add Files"))
        add_button.set_size_request(80, -1)
        add_button.connect("clicked", on_add_files_clicked)

        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        button_box.set_halign(Gtk.Align.END)
        button_box.set_margin_top(6)
        button_box.append(add_button)

        vbox.append(header_label)
        vbox.append(frame)
        vbox.append(button_box)
        return self.build_option_widget(option, vbox, no_label=True)

    # FileChooserEntry
    def _generate_directory(self, option, value, default) -> Gtk.Widget:
        """Generate a file chooser button to select a directory."""

        def on_changed(entry):
            """Action triggered when the field's content changes."""
            text = entry.get_text()
            self.changed.fire(option_key, text)

        option_key = option["option"]
        warn_if_non_writable_parent = bool(option.get("warn_if_non_writable_parent"))

        if not value:
            value = default

        directory_chooser = FileChooserEntry(
            title=_("Select folder"),
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            warn_if_non_writable_parent=warn_if_non_writable_parent,
            text=value,
            default_path=self.default_directory if not value else None,
        )
        directory_chooser.connect("changed", on_changed)
        directory_chooser.set_valign(Gtk.Align.CENTER)
        return self.build_option_widget(option, directory_chooser)

    # EditableGrid
    def _generate_mapping(self, option, value, default) -> Gtk.Widget:
        """Adds an editable grid widget"""

        option_key = option["option"]
        notes_option_key = option.get(NOTES_OPTION_KEY, None)

        def on_changed(widget) -> None:
            values: dict[Any, Any] = {}
            notes: dict[Any, Any] = {}
            for data_val in widget.get_data():
                values[data_val[0]] = data_val[1]
                # Skip over empty notes
                if notes_option_key and data_val[2]:
                    notes[data_val[0]] = data_val[2]

            self.changed.fire(option_key, values)
            if notes_option_key:
                # Update the notes option key as well
                self.changed.fire(notes_option_key, notes)

        mapping_columns = list(option.get(MAPPING_COLUMNS_KEY) or [_("Key"), _("Value")])
        grid_values: list[list[Any]] = []

        value = value or default or {}
        if not isinstance(value, dict):
            logger.error("Invalid value of type %s passed to grid widget: %s", type(value), value)
            value_dict = {}
        else:
            value_dict = value

        for row_key, row_value in value_dict.items():
            grid_values.append([row_key, row_value])

        # Handle case of adding notes as the 3rd column
        if notes_option_key:
            mapping_columns.append(_("Notes"))
            grid_notes = self.get_setting(notes_option_key, {})
            if not isinstance(grid_notes, dict):
                logger.error(
                    'Notes field "%s" is not a dictionary: type=%s, value="%s"',
                    notes_option_key,
                    type(grid_notes),
                    grid_notes,
                )
                # Add empty note for each row
                for grid_value in grid_values:
                    grid_value.append("")
            else:
                for grid_value in grid_values:
                    row_note = grid_notes.get(grid_value[0], "")
                    grid_value.append(row_note)

        grid = EditableGrid(grid_values, columns=mapping_columns)
        grid.connect("changed", on_changed)
        return self.build_option_widget(option, grid)

    @staticmethod
    def on_query_tooltip(_widget, _x, _y, _keybmode, tooltip, text):  # pylint: disable=unused-argument
        """Prepare a custom tooltip with a fixed width"""
        label = Label(text)
        label.set_use_markup(True)
        label.set_max_width_chars(60)
        tooltip.set_custom(label)
        return True

    # Option access

    @abstractmethod
    def get_setting(self, option_key: str, default: Any) -> Any:
        """Reads the current value for a specific setting; this method must be
        implemented by a subclass."""
        raise NotImplementedError()

    def get_default(self, option: dict[str, Any]) -> Any:
        """Returns the default value from the option; if it is callable, this calls
        it to get the actual default."""
        return self._evaluate_option("default", default=None, option=option)

    def get_visibility(self, option: dict[str, Any]) -> bool:
        """Extracts the 'visible' option; if the option is missing this returns
        True, and if it is callable this calls it. Subclasses can add further conditions."""
        return self._evaluate_flag_option("visible", option)

    def get_condition(self, option: dict[str, Any]) -> bool:
        """Extracts the 'condition' option; but also the 'conditional_on' option, and if both
        are present, then if either indicates the control should be disabled this will be false.."""
        condition = self._evaluate_flag_option("condition", option)
        conditional_on = option.get("conditional_on")

        if conditional_on:
            conditional_on_default = self.get_default(self.options[conditional_on])
            if not self.get_setting(conditional_on, conditional_on_default):
                return False

        container = self.option_containers[option["option"]]

        for child in get_widget_children(container):
            if hasattr(child, "blocks_sensitivity") and child.blocks_sensitivity:
                return False

        return condition

    def _evaluate_flag_option(self, key: str, option: dict[str, Any]) -> bool:
        """Evaluates a flag option; if is None or missing this returns True, and if
        it is callable this calls it (as with _evaluate_option) and converts
        the result to a bool."""
        flag = self._evaluate_option(key, default=True, option=option)
        return bool(flag) if flag is not None else True

    def _evaluate_option(self, key: str, default: Any, option: dict[str, Any]) -> Any:
        """Evaluates an option; if is missing, then function returns 'default', and
        if it is callable this calls it, passing the option key, generator's args and kwargs.

        The callable may take fewer arguments; if so, this will pass as many argments
        as it will take, even if that is none at all."""

        if key not in option:
            return default

        value = option[key]
        return self.evaluate_option_value(value, option=option)

    def evaluate_option_value(self, value: Any, option: dict[str, Any]) -> Any:
        """Evaluates the 'value' given, if it is callable. If not, this method just
        returns the 'value'.

        The 'value' is called with the option-key and then all the callback arguments
        given to this generator's __init__. If the 'value' takes fewer arguments than
        this, trailing arguments are omitted."""
        if callable(value):
            sig = signature(value)
            argcount = len(sig.parameters)

            option_key = option["option"]
            argsneeded = 1 + len(self.callback_args)

            if argcount >= argsneeded:  # enough declared args?
                return value(option_key, *self.callback_args, **self.callback_kwargs)
            elif any(p.kind == Parameter.VAR_POSITIONAL for p in sig.parameters.values()):  # unlimited args via *args?
                return value(option_key, *self.callback_args, **self.callback_kwargs)
            elif argcount == 0:  # no args?
                return value(**self.callback_kwargs)
            else:  # any other number of args
                args = list(self.callback_args)
                args.insert(0, option_key)
                args = args[:argcount]
                return value(*args, **self.callback_kwargs)

        return value


class SectionFrame(Gtk.Frame):
    """A frame that is styled to have particular margins, and can have its frame hidden.
    This leaves the content but removes the margins and borders and all that, so it looks
    like the frame was never there."""

    def __init__(self, section, **kwargs):
        super().__init__(label=section, **kwargs)
        self.section = section
        self.vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(self.vbox)
        self.add_css_class("section-frame")

    def has_visible_children(self):
        return any(c.get_visible() for c in get_widget_children(self.vbox))


class WidgetWarningMessageBox(Gtk.Box):
    """A box to display a message with an icon inside the configuration dialog."""

    def __init__(self, icon_name, margin_start=18, margin_end=18, margin_bottom=6, margin_left=None, margin_right=None):
        # Accept legacy margin_left/margin_right kwargs for compatibility
        if margin_left is not None:
            margin_start = margin_left
        if margin_right is not None:
            margin_end = margin_right
        super().__init__(
            spacing=6,
            visible=False,
            margin_start=margin_start,
            margin_end=margin_end,
            margin_bottom=margin_bottom,
        )

        self.image = Gtk.Image()
        self.image.set_from_icon_name(icon_name)
        self.image.set_icon_size(Gtk.IconSize.LARGE)
        self.append(self.image)
        self.label = Gtk.Label(xalign=0)
        self.label.set_wrap(True)
        self.append(self.label)

    def show_markup(self, markup, icon_name=None) -> bool:
        """Displays the markup given, and shows this box. If markup is empty or None,
        this hides the box instead. If icon_name is given, the box's icon is switched
        to it. Returns the new visibility."""
        visible = bool(markup)

        if markup:
            self.label.set_markup(str(markup))
            if icon_name:
                self.image.set_from_icon_name(icon_name)

        self.set_visible(visible)
        return visible


class ConfigMessageBox(WidgetWarningMessageBox):
    def __init__(self, message, icon_name, **kwargs):
        self.message = message
        super().__init__(icon_name, **kwargs)

        if not callable(message):
            text = gtk_safe(message)

            if text:
                self.label.set_markup(str(text))

    def update_message(self, option: dict[str, Any], generator: WidgetGenerator) -> bool:
        try:
            text = generator.evaluate_option_value(self.message, option)
        except Exception as err:
            logger.exception("Unable to generate configuration warning: %s", err)
            text = gtk_safe(str(err))

        return self.show_markup(text)


class ConfigWarningBox(ConfigMessageBox):
    def __init__(self, warning):
        super().__init__(warning, icon_name="dialog-warning")


class ConfigErrorBox(ConfigMessageBox):
    def __init__(self, error):
        super().__init__(error, icon_name="dialog-error")

    @property
    def blocks_sensitivity(self):
        """Called to check if the wrapper should be made insensitive
        because of this error box."""
        return self.get_visible()
