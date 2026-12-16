from abc import abstractmethod
from collections.abc import Iterable
from gettext import gettext as _
from sys import float_info
from typing import Any, cast

from gi.repository import Gdk, Gio, GObject, Gtk

from lutris.gui.widgets.common import EditableGrid, Label
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION


class _OptionTypeItem(GObject.Object):
    """Represents one item in the option type dropdown menu

    It holds the name of the type used to create an option widget
    description of the type
    """

    desc = GObject.Property(type=str, default="")
    id = GObject.Property(type=str, default="")


WIDGET_TYPE_MODEL: list[_OptionTypeItem] = [
    _OptionTypeItem(desc=_("Select a type for the option field"), id=""),
    _OptionTypeItem(id="label", desc=_("UI label")),
    _OptionTypeItem(id="string", desc=_("Text Field")),
    _OptionTypeItem(id="bool", desc=_("Switch")),
    _OptionTypeItem(id="range", desc=_("Spin Box")),
    _OptionTypeItem(id="choice", desc=_("Combo Box")),
    _OptionTypeItem(id="choice_with_entry", desc=_("Combo Box with text entry")),
    _OptionTypeItem(id="choice_with_search", desc=_("Combo Box with filtering")),
    _OptionTypeItem(id="file", desc=_("File Chooser with Text Entry")),
    _OptionTypeItem(id="multiple_file", desc=_("Multi File Chooser")),
    _OptionTypeItem(id="directory", desc=_("Directory Chooser")),
    _OptionTypeItem(id="mapping", desc=_("Editable Grid (Key -> Value map)")),
    _OptionTypeItem(id="command_line", desc=_("File Chooser with text entry and shell quoting")),
]
CHOICE_WIDGET_TYPES = {"choice", "choice_with_entry", "choice_with_search"}
RANGE_WIDGET_TYPES = {
    "range",
}
FILE_CHOOSER_WIDGET_TYPES = {"file", "multiple_file", "command_line"}
DEFAULT_WIDGET_TYPE = "string"


def _find_widget_type_index(type_string: str) -> int | None:
    for idx, option_type_item in enumerate(WIDGET_TYPE_MODEL):
        if option_type_item.id == type_string:
            return idx
    return None


FALSE_STRINGS = ["false", "no", "off", "0"]
ICON_NAME_STATE_LIST = [("changes-prevent-symbolic", False), ("changes-allow-symbolic", True)]


class IconToggleButton(Gtk.Button):
    """
    Button that swaps between multiple icons when clicked
    """

    __gsignals__ = {"index-changed": (GObject.SIGNAL_RUN_FIRST, None, (bool,))}

    def __init__(self, icon_name_states=ICON_NAME_STATE_LIST, init_index=0, **kwargs):
        super().__init__(**kwargs)
        self._icon_name_states = icon_name_states
        self._index = init_index % len(self._icon_name_states)

        self.set_icon_name(self._icon_name_states[self._index][0])

        def increment_index(_button):
            self.index = (self._index + 1) % len(self._icon_name_states)

        self.connect("clicked", increment_index)

        self.set_tooltip_text(_("If locked, this field will not be saved to option object when writing the JSON file"))

    @property
    def index(self) -> int:
        return self._index

    @index.setter
    def index(self, value):
        self._index = value
        self.set_icon_name(self._icon_name_states[self._index][0])
        self.emit("index-changed", self._icon_name_states[self._index][1])

    def get_active(self) -> bool:
        return self._icon_name_states[self._index][1]


# Replicates clear() functionality for the EditableGrid
def _clear_editable_grid(grid: EditableGrid) -> None:
    child = grid._listbox.get_first_child()
    row_idx = 0
    while child is not None:
        next_child = child.get_next_sibling()
        entries: list[Gtk.Entry] = grid._rows.pop(0)
        delete_button = None
        if isinstance(child, Gtk.ListBoxRow):
            if box := child.get_child():
                delete_button = box.get_last_child()
        if delete_button:
            grid._button_size_group.remove_widget(delete_button)

        for entry, size_group in zip(entries, grid._column_size_groups):
            size_group.remove_widget(entry)
        grid._listbox.remove(child)
        child = next_child
        row_idx += 1


ChoicesArray = list[tuple[str, str]]


class OptionItem(GObject.Object):
    """Represents runner definition option item

    It holds thef fields needed to create widgets for the option
    """

    option = GObject.Property(type=str, default="")
    type_id = GObject.Property(type=str, default=DEFAULT_WIDGET_TYPE)
    section = GObject.Property(type=str, default="")
    label = GObject.Property(type=str, default="")
    argument = GObject.Property(type=str, default="")
    help = GObject.Property(type=str, default="")
    default = GObject.Property(type=str, default="")
    advanced = GObject.Property(type=bool, default=False)
    choices = GObject.Property(type=object)
    min = GObject.Property(type=float, default=0)
    max = GObject.Property(type=float, default=0)
    visible = GObject.Property(type=bool, default=True)
    conditional_on = GObject.Property(type=str, default="")
    warn_if_non_writable_parent = GObject.Property(type=bool, default=False)

    # Helper members used to determine if certain fiedls should be serialized
    serialize_default: bool = True
    serialize_advanced: bool = False
    serialize_visible: bool = False
    serialize_warn_if_non_writable_parent: bool = False

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.choices = []

    def to_dict(self) -> dict[str, Any]:
        """Helper to convert OptionItem to dictionary for serialization"""
        options_dict: dict[str, Any] = {}
        if self.option:
            options_dict["option"] = self.option

        if self.type_id:
            options_dict["type"] = self.type_id
        if self.section:
            options_dict["section"] = self.section
        if self.label:
            options_dict["label"] = self.label
        if self.argument:
            options_dict["argument"] = self.argument
        if self.help:
            options_dict["help"] = self.help

        # Serialize the default state if the enabled button is active
        if self.serialize_default:
            if self.type_id != "bool":
                options_dict["default"] = self.default
            else:
                options_dict["default"] = bool(self.default.lower() not in FALSE_STRINGS)

        # Editable Grid should return a list of tuples of size 2
        if self.choices and self.type_id in CHOICE_WIDGET_TYPES:
            options_dict["choices"] = {choice[0]: choice[1] for choice in self.choices}

        # Serialize the "advanced" value if either the enabled button is active
        # or the state is different than the default
        if self.serialize_advanced:
            options_dict["advanced"] = self.advanced

        if self.type_id in RANGE_WIDGET_TYPES:
            options_dict["min"] = self.min
            options_dict["max"] = self.max

        # Serialize the "visible" value if either the enabled button is active
        # or the state is different than the default
        if self.serialize_visible:
            options_dict["visible"] = self.visible

        if self.conditional_on:
            options_dict["conditional_on"] = self.conditional_on

        # Serialize the "warn if parent directory is not writable" value if either the enabled button is active
        # or the state is different than the default
        if self.serialize_warn_if_non_writable_parent:
            options_dict["warn_if_non_writable_parent"] = self.warn_if_non_writable_parent

        return options_dict

    def from_dict(self, option_dict: dict[str, Any]) -> bool:
        """Set the values in this OptionItem from a dictionary"""

        if not option_dict:
            return False

        self.option = option_dict.get("option", "")
        self.type_id = option_dict.get("type") or DEFAULT_WIDGET_TYPE
        self.section = option_dict.get("section", "")
        self.label = option_dict.get("label", "")
        self.argument = option_dict.get("argument", "")
        self.help = option_dict.get("help", "")
        # Convert a boolean default to a if the type is bool
        self.default = str(option_dict.get("default", ""))
        self.advanced = option_dict.get("advanced", False)
        choices = option_dict.get("choices", [])
        self.choices.clear()
        if isinstance(choices, dict):
            for key, value in choices.items():
                self.choices.append((key, value))
        elif isinstance(choices, list):
            for choice in choices:
                # Add each choice array element that has exactly 2 entries
                if isinstance(choice, list) and len(choice) == 2:
                    self.choices.append((choice[0], choice[1]))

        self.min = float(option_dict.get("min", 0))
        self.max = float(option_dict.get("max", 0))
        self.visible = option_dict.get("visible", True)
        self.conditional_on = option_dict.get("conditional_on", "")
        self.warn_if_non_writable_parent = option_dict.get("warn_if_non_writable_parent", False)

        # Initialize the serialize_* members
        self.serialize_default = "default" in option_dict
        self.serialize_advanced = "advanced" in option_dict
        self.serialize_visible = "visible" in option_dict
        self.serialize_warn_if_non_writable_parent = "warn_if_non_writable_parent" in option_dict

        return True


class OptionView(Gtk.Box):
    """
    Encapsulates the widgets used for creationg a single option entry for the widget generator
    """

    __gsignals__ = {"changed": (GObject.SIGNAL_RUN_FIRST, None, ())}

    DEFAULT_ADVANCED_STATE = False
    DEFAULT_VISIBLE_STATE = True
    DEFAULT_WARN_IF_NON_WRITABLE_PARENT = True

    def __init__(self, **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)

        self.changed_handler_id: int | None = None

        self._option_entry = Gtk.Entry()
        self._option_box = self._get_option_box()

        self._type_id = ""
        self._type_dropdown = Gtk.DropDown(model=self._get_type_list_store(), factory=self._get_type_factory())
        self._type_box = self._get_type_box()

        self._section_entry = Gtk.Entry()
        self._section_box = self._get_section_box()

        self._label_entry = Gtk.Entry()
        self._label_box = self._get_label_box()

        self._argument_entry = Gtk.Entry()
        self._argument_box = self._get_argument_box()

        self._help_entry = Gtk.Entry()
        self._help_box = self._get_help_box()

        self._default_enabled_button = IconToggleButton()
        self._default_entry: Gtk.Entry | Gtk.Switch = Gtk.Entry()
        self._default_box = self._get_default_box()

        self._advanced_enabled_button = IconToggleButton()
        self._advanced_entry = Gtk.Switch(active=OptionView.DEFAULT_ADVANCED_STATE, valign=Gtk.Align.CENTER)
        self._advanced_entry.set_sensitive(False)
        self._advanced_box = self._get_advanced_box()

        self._choice_grid = EditableGrid(data={}, columns=["Key", "Value"])
        self._choices_box = self._get_choices_box()

        self._min_entry = Gtk.SpinButton()
        self._min_box = self._get_min_box()

        self._max_entry = Gtk.SpinButton()
        self._max_box = self._get_max_box()

        self._visible_enabled_button = IconToggleButton()
        self._visible_entry = Gtk.Switch(active=OptionView.DEFAULT_VISIBLE_STATE, valign=Gtk.Align.CENTER)
        self._visible_entry.set_sensitive(False)
        self._visible_box = self._get_visible_box()

        self._conditional_on_entry = Gtk.Entry()
        self._conditional_on_box = self._get_conditional_on_box()

        self._warn_if_non_writable_parent_enabled_button = IconToggleButton()
        self._warn_if_non_writable_parent_entry = Gtk.Switch(
            active=OptionView.DEFAULT_WARN_IF_NON_WRITABLE_PARENT, valign=Gtk.Align.CENTER
        )
        self._warn_if_non_writable_parent_entry.set_sensitive(False)
        self._warn_if_non_writable_parent_box = self._get_warn_if_non_writable_parent_box()

        self.append(self._option_box)
        self._option_box.set_margin_top(2)
        self.append(self._label_box)
        self._label_box.set_margin_top(2)
        self.append(self._section_box)
        self._section_box.set_margin_top(2)
        self.append(self._argument_box)
        self._argument_box.set_margin_top(2)
        self.append(self._help_box)
        self._help_box.set_margin_top(2)
        self.append(self._type_box)
        self._type_box.set_margin_top(2)
        self.append(self._default_box)
        self._default_box.set_margin_top(2)
        self.append(self._choices_box)
        self._choices_box.set_margin_top(2)
        self.append(self._min_box)
        self._min_box.set_margin_top(2)
        self.append(self._max_box)
        self._max_box.set_margin_top(2)
        self.append(self._advanced_box)
        self._advanced_box.set_margin_top(2)
        self.append(self._visible_box)
        self._visible_box.set_margin_top(2)
        self.append(self._conditional_on_box)
        self._conditional_on_box.set_margin_top(2)
        self.append(self._warn_if_non_writable_parent_box)
        self._conditional_on_box.set_margin_top(2)

        self.update_widgets()

    @staticmethod
    def _get_type_list_store():
        """Build a ListStore with available types."""
        type_list_store = Gio.ListStore(item_type=_OptionTypeItem)

        for widget_type_item in WIDGET_TYPE_MODEL:
            type_list_store.append(widget_type_item)
        return type_list_store

    @staticmethod
    def _get_type_factory() -> Gtk.ListItemFactory:
        """Returns a factory that is used for the display of the widgets associated with the type
        dropdown list store"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            list_item.set_child(Gtk.Label(xalign=0))

        def on_bind(_factory, list_item: Gtk.ListItem):
            label = list_item.get_child()
            option_type_item = list_item.get_item()
            if isinstance(label, Gtk.Label) and isinstance(option_type_item, _OptionTypeItem):
                label.set_text(option_type_item.desc)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory

    def store_to_item(self, option_item: OptionItem) -> bool:
        """Copy the widget values to the OptionItem object"""
        if option := self._option_entry.get_text():
            option_item.option = option

        type_option_idx = self._type_dropdown.get_selected()
        type_id = None
        if type_option_idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(type_option_idx)
            if item:
                type_id = item.id

        if type_id is not None:
            option_item.type_id = type_id
        if section := self._section_entry.get_text():
            option_item.section = section
        if label := self._label_entry.get_text():
            option_item.label = label
        if argument := self._argument_entry.get_text():
            option_item.argument = argument
        if help_val := self._help_entry.get_text():
            option_item.help = help_val

        # Serialize the default state if the enabled button is active
        if self._default_enabled_button.get_active():
            default = self._default_entry
            if isinstance(default, Gtk.Entry):
                option_item.default = default.get_text()
            elif isinstance(default, Gtk.Switch):
                option_item.default = str(default.get_active())

        # Editable Grid should return a list of tuples of size 2
        if (choices := self._choice_grid.get_data()) and type_id in CHOICE_WIDGET_TYPES:
            option_item.choices = [(choice[0], choice[1]) for choice in choices]

        option_item.advanced = self._advanced_entry.get_active()

        if (min_val := self._min_entry.get_text()) and type_id in RANGE_WIDGET_TYPES:
            option_item.min = float(min_val)

        if (max_val := self._max_entry.get_text()) and type_id in RANGE_WIDGET_TYPES:
            option_item.max = float(max_val)

        option_item.visible = self._visible_entry.get_active()

        if conditional_on := self._conditional_on_entry.get_text():
            option_item.conditional_on = conditional_on

        option_item.warn_if_non_writable_parent = self._warn_if_non_writable_parent_entry.get_active()

        # Set the serialize state if the enabled buttons are active
        option_item.serialize_default = self._default_enabled_button.get_active()
        option_item.serialize_advanced = self._advanced_enabled_button.get_active()
        option_item.serialize_visible = self._visible_enabled_button.get_active()
        option_item.serialize_warn_if_non_writable_parent = (
            self._warn_if_non_writable_parent_enabled_button.get_active()
        )
        return True

    def set_from_item(self, option_item: OptionItem) -> None:
        """Populate widget fields from OptionItem"""
        self._option_entry.set_text(option_item.option)
        if type_idx := _find_widget_type_index(option_item.type_id):
            self._type_dropdown.set_selected(type_idx)
        self._section_entry.set_text(option_item.section)
        self._label_entry.set_text(option_item.label)
        self._argument_entry.set_text(option_item.argument)
        self._help_entry.set_text(option_item.help)

        if isinstance(self._default_entry, Gtk.Entry):
            self._default_entry.set_text(option_item.default)
        elif isinstance(self._default_entry, Gtk.Switch):
            self._default_entry.set_active(option_item.default.lower() not in FALSE_STRINGS)

        self._advanced_entry.set_active(option_item.advanced)

        _clear_editable_grid(self._choice_grid)

        for choice in option_item.choices:
            self._choice_grid._append_row(list(choice))

        self._min_entry.set_text(str(option_item.min))
        self._max_entry.set_text(str(option_item.max))
        self._visible_entry.set_active(option_item.visible)
        self._conditional_on_entry.set_text(option_item.conditional_on)
        self._warn_if_non_writable_parent_entry.set_active(option_item.warn_if_non_writable_parent)

        # Set the enable buttons on based if the OptionItem.serialize_* props are set
        self._default_enabled_button.index = int(option_item.serialize_default)
        self._advanced_enabled_button.index = int(option_item.serialize_advanced)
        self._visible_enabled_button.index = int(option_item.serialize_visible)
        self._warn_if_non_writable_parent_enabled_button.index = int(option_item.serialize_warn_if_non_writable_parent)

    def update_widgets(self):
        """Update widget visibility when a change event occurs"""
        self._update_choices_visibility()
        self._update_range_visibility()

    def connect_option_name_changed(self, callable, *args):
        """Supply a callable to connect to the changed event of the Option field
        This can be used by an expander or label to update its text as the option is modified
        """
        self._option_entry.connect("changed", callable, *args)

    # "option" methods
    def _get_option_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Option"))
        box.append(label)

        self._option_entry.set_max_length(150)
        self._option_entry.set_tooltip_text(_("Name of option to set for field"))
        self._option_entry.connect("changed", self._on_option_changed)
        box.append(self._option_entry)
        self._option_entry.set_hexpand(True)
        return box

    def _on_option_changed(self, widget):
        self.emit("changed")

    # "type" methods
    def _get_type_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Type"))

        if type_idx := _find_widget_type_index(DEFAULT_WIDGET_TYPE):
            self._type_dropdown.set_selected(type_idx)

        type_option_idx = self._type_dropdown.get_selected()
        type_id = None
        if type_option_idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(type_option_idx)
            if item:
                type_id = item.id
        if type_id is not None:
            self._type_id = type_id
        self._type_dropdown.connect("notify::selected", self._on_type_changed)

        box.append(label)
        box.append(self._type_dropdown)
        self._type_dropdown.set_hexpand(True)

        return box

    def _on_type_changed(self, widget: Gtk.DropDown, _pspec):
        """Action called when type drop down is changed."""
        idx = widget.get_selected()
        new_type = ""
        if idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(idx)
            if item:
                new_type = item.id

        old_type = self._type_id
        self._update_default_box(new_type=new_type, old_type=old_type)
        self.update_widgets()
        self._type_id = new_type
        self.emit("changed")

    # "section" methods
    def _get_section_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Section"))
        box.append(label)

        self._section_entry.set_max_length(150)
        self._section_entry.set_tooltip_text(_("Creates frame box around option if non-empty"))
        self._section_entry.connect("changed", self._on_section_changed)
        box.append(self._section_entry)
        self._section_entry.set_hexpand(True)
        return box

    def _on_section_changed(self, widget):
        self.emit("changed")

    # "label" methods
    def _get_label_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Label"))
        box.append(label)

        self._label_entry.set_max_length(150)
        self._label_entry.set_tooltip_text(_("Human readable label for option"))
        self._label_entry.connect("changed", self._on_label_changed)
        box.append(self._label_entry)
        self._label_entry.set_hexpand(True)
        return box

    def _on_label_changed(self, widget):
        self.emit("changed")

    # "argument" methods
    def _get_argument_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Argument"))
        box.append(label)

        self._argument_entry.set_max_length(150)
        self._argument_entry.set_tooltip_text(
            _("Argument key provided with launching the game when option has a value")
        )
        self._argument_entry.connect("changed", self._on_argument_changed)
        box.append(self._argument_entry)
        self._argument_entry.set_hexpand(True)
        return box

    def _on_argument_changed(self, widget):
        self.emit("changed")

    # "help" methods
    def _get_help_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Help"))
        box.append(label)

        self._help_entry.set_max_length(150)
        self._help_entry.set_tooltip_text(_("Help text provided when hovering above the option"))
        self._help_entry.connect("changed", self._on_help_changed)
        box.append(self._help_entry)
        self._help_entry.set_hexpand(True)
        return box

    def _on_help_changed(self, widget):
        self.emit("changed")

    # "default" methods
    def _get_default_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Default"))
        self._default_entry.set_tooltip_text(_("Default value for this option"))
        self._default_entry.connect("changed", self._on_default_changed)

        def toggle_sensitivity(_widget, state):
            self._default_entry.set_sensitive(state)

        # toggle sensitivity of widget when the enabled button selected index changes
        self._default_enabled_button.connect("index-changed", toggle_sensitivity)
        box.append(label)
        box.append(self._default_entry)
        box.append(self._default_enabled_button)
        # Set the default entry box to be enabled by default
        self._default_enabled_button.index = 1
        self._default_entry.set_hexpand(True)

        return box

    def _update_default_box(self, new_type, old_type):
        if new_type == old_type:
            return

        if new_type == "bool":
            if not isinstance(self._default_entry, Gtk.Switch):
                if self._default_entry:
                    self._default_entry.unparent()
                self._default_entry = Gtk.Switch(
                    active=False,
                    valign=Gtk.Align.CENTER,
                )
                self._default_entry.set_tooltip_text(_("Default value for this option"))
                self._default_entry.connect("notify::active", self._on_default_changed)
                self._default_box.append(self._default_entry)  # Don't expand Switch button for styling
        else:
            if not isinstance(self._default_entry, Gtk.Entry):
                if self._default_entry:
                    self._default_entry.unparent()
                self._default_entry = Gtk.Entry()
                self._default_entry.set_max_length(150)
                self._default_entry.set_tooltip_text(_("Default value for this option"))
                self._default_entry.connect("changed", self._on_default_changed)
                self._default_box.append(self._default_entry)
                self._default_entry.set_hexpand(True)

    def _on_default_changed(self, widget, gparam=None):
        self.emit("changed")

    # "Advanced" methods
    def _get_advanced_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Advanced"))

        self._advanced_entry.connect("notify::active", self._on_advanced_changed)
        self._advanced_entry.set_tooltip_text(_("If set, the option is only shown when the Advanced setting is active"))

        def toggle_sensitivity(widget, state):
            self._advanced_entry.set_sensitive(state)

        # toggle sensitivity of widget when the enabled button selected index changes
        self._advanced_enabled_button.connect("index-changed", toggle_sensitivity)
        box.append(label)
        box.append(self._advanced_entry)
        box.append(self._advanced_enabled_button)
        return box

    def _on_advanced_changed(self, switch, gparam):
        self.emit("changed")

    # "choices" methods
    def _get_choices_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Choices"))

        # Add placeholder text for the key value columns
        for grid_row in self._choice_grid._rows:
            for grid_entry in grid_row:
                grid_entry.set_placeholder_text((_("<blank>")))
        self._choice_grid.connect("changed", self._on_choices_changed)

        box.append(label)
        box.append(self._choice_grid)
        self._choice_grid.set_hexpand(True)

        return box

    def _update_choices_visibility(self):
        if not (self._choices_box and self._type_dropdown):
            return

        type_idx = self._type_dropdown.get_selected()
        type_id = ""
        if type_idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(type_idx)
            if item:
                type_id = item.id

        if type_id in CHOICE_WIDGET_TYPES:
            self._choices_box.set_visible(True)
        else:
            self._choices_box.set_visible(False)

    def _on_choices_changed(self, widget):
        self.emit("changed")

    # "min" methods
    def _get_min_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Min"))
        box.append(label)

        adjustment = Gtk.Adjustment(value=0.0, lower=-float_info.max, upper=float_info.max, step_increment=1)
        self._min_entry.set_adjustment(adjustment)
        self._min_entry.set_tooltip_text(
            _("Set minimum value for a Spin Box. Only applicable when the option type is 'range'")
        )
        self._min_entry.connect("changed", self._on_min_changed)
        box.append(self._min_entry)
        self._min_entry.set_hexpand(True)
        return box

    def _on_min_changed(self, widget):
        self.emit("changed")

    # "max" methods
    def _get_max_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Max"))
        box.append(label)

        adjustment = Gtk.Adjustment(value=0.0, lower=-float_info.max, upper=float_info.max, step_increment=1)
        self._max_entry.set_adjustment(adjustment)
        self._max_entry.set_tooltip_text(
            _("Set maximum value for a Spin Box. Only applicable when the option type is 'range'")
        )
        self._max_entry.connect("changed", self._on_max_changed)
        box.append(self._max_entry)
        self._max_entry.set_hexpand(True)
        return box

    def _on_max_changed(self, widget):
        self.emit("changed")

    # "range" methods
    # combines min and max fields
    def _update_range_visibility(self):
        if not (self._min_box and self._max_box and self._type_dropdown):
            return

        type_idx = self._type_dropdown.get_selected()
        type_id = ""
        if type_idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(type_idx)
            if item:
                type_id = item.id

        if type_id in RANGE_WIDGET_TYPES:
            self._min_box.set_visible(True)
            self._max_box.set_visible(True)
        else:
            self._min_box.set_visible(False)
            self._max_box.set_visible(False)

    # "visible" methods
    def _get_visible_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Visible"))

        self._visible_entry.connect("notify::active", self._on_visible_changed)
        self._visible_entry.set_tooltip_text(_("When set to false option will not appear in UI"))

        def toggle_sensitivity(widget, state):
            self._visible_entry.set_sensitive(state)

        # toggle sensitivity of widget when the enabled button selected index changes
        self._visible_enabled_button.connect("index-changed", toggle_sensitivity)
        box.append(label)
        box.append(self._visible_entry)
        box.append(self._visible_enabled_button)
        return box

    def _on_visible_changed(self, switch, gparam):
        self.emit("changed")

    # "conditional_on" methods
    def _get_conditional_on_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Conditional On"))
        box.append(label)

        self._conditional_on_entry.set_max_length(150)
        self._conditional_on_entry.set_tooltip_text(
            _(
                "Enables this control based on the boolean value of the referenced option in this field."
                " If the referenced option doesn't exist, the control will be disabled"
            )
        )
        self._conditional_on_entry.connect("changed", self._on_conditional_on_changed)
        box.append(self._conditional_on_entry)
        self._conditional_on_entry.set_hexpand(True)
        return box

    def _on_conditional_on_changed(self, widget):
        self.emit("changed")

    # "Warn if non writable parent" methods
    def _get_warn_if_non_writable_parent_box(self):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_("Warn if non-writable parent"))

        self._warn_if_non_writable_parent_entry.connect("notify::active", self._on_warn_if_non_writable_parent_changed)
        self._warn_if_non_writable_parent_entry.set_tooltip_text(
            _("Triggers a warning if the parent directory for a File Chooser option is not writable")
        )

        def toggle_sensitivity(widget, state):
            self._warn_if_non_writable_parent_entry.set_sensitive(state)

        # toggle sensitivity of widget when the enabled button selected index changes
        self._warn_if_non_writable_parent_enabled_button.connect("index-changed", toggle_sensitivity)

        box.append(label)
        box.append(
            self._warn_if_non_writable_parent_entry,
        )
        box.append(self._warn_if_non_writable_parent_enabled_button)
        return box

    def _on_warn_if_non_writable_parent_changed(self, switch, gparam):
        self.emit("changed")


class BaseRunnerConfigBox(Gtk.Box):
    __gsignals__ = {"changed": (GObject.SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)

    @abstractmethod
    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Serialize Box fields to dict for use with saving to a file"""
        raise NotImplementedError()

    @abstractmethod
    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Read Box fields from dict for use with loading config settings"""
        raise NotImplementedError()


class BaseConfigListBox(BaseRunnerConfigBox):
    def __init__(self, data, *, dict_key: str, **kwargs):
        super().__init__(**kwargs)

        self.dict_key = dict_key
        self._buttons = []
        self._add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self._add_button.set_visible(True)
        self._buttons.append(self._add_button)
        self._add_button.connect("clicked", self._append_to_list_store)

        self._list_store = Gio.ListStore(item_type=OptionItem)
        selection = Gtk.NoSelection(model=self._list_store)

        self._list_view = Gtk.ListView(model=selection, factory=self._get_option_factory())

        scrollable_window = Gtk.ScrolledWindow()
        scrollable_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrollable_window.set_size_request(400, -1)
        scrollable_window.set_child(self._list_view)

        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        for button in self._buttons:
            button_box.append(button)
        self.append(button_box)
        self.append(scrollable_window)
        scrollable_window.set_vexpand(True)

        self._remove_list_item = None
        action_id = "remove"
        remove_action = Gio.SimpleAction.new(name=action_id)
        remove_action.connect("activate", self._on_delete_row)
        option_action_group = Gio.SimpleActionGroup()
        option_action_group.insert(remove_action)
        self.insert_action_group("option", option_action_group)

        menu = Gio.Menu()
        menu.append(_("Remove"), f"option.{action_id}")
        self._popup_menu = Gtk.PopoverMenu.new_from_model(menu)

    def _get_option_factory(self) -> Gtk.ListItemFactory:
        """Returns a factory that is used to display each OptionBox"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            delete_button = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
            delete_button.set_valign(Gtk.Align.CENTER)

            delete_button.connect("clicked", self._remove_from_list_store, list_item)

            # Used to handle the button pressed for the OptionBox widgets
            click_gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            click_gesture.connect("pressed", self._show_menu, list_item)

            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)

            option_box = OptionView()
            expander = Gtk.Expander()
            expander.set_expanded(True)
            expander.set_child(option_box)
            expander.add_controller(click_gesture)

            def on_option_name_changed(option_name_widget):
                expander.set_label(option_name_widget.get_text())

            option_box.connect_option_name_changed(on_option_name_changed)
            hbox.append(expander)
            expander.set_hexpand(True)
            expander.set_vexpand(True)
            hbox.append(delete_button)

            list_item.set_child(hbox)

        def on_bind(_factory, list_item: Gtk.ListItem):
            hbox = list_item.get_child()
            expander = hbox.get_first_child() if hbox else None
            option_box = expander.get_child() if isinstance(expander, Gtk.Expander) else None
            option_item = list_item.get_item()
            if isinstance(option_box, OptionView) and isinstance(option_item, OptionItem):

                def store_to_item(_widget):
                    _widget.store_to_item(option_item)

                option_box.set_from_item(option_item)
                option_box.changed_handler_id = option_box.connect("changed", store_to_item)

        def on_unbind(_factory, list_item: Gtk.ListItem):
            hbox = list_item.get_child()
            expander = hbox.get_first_child() if hbox else None
            option_box = expander.get_child() if isinstance(expander, Gtk.Expander) else None
            option_item = list_item.get_item()
            if isinstance(option_box, OptionView) and isinstance(option_item, OptionItem):
                option_box.store_to_item(option_item)
                if isinstance(handler_id := option_box.changed_handler_id, int):
                    option_box.disconnect(handler_id)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)
        return factory

    @staticmethod
    def _get_option_header_factory() -> Gtk.ListItemFactory:
        """Returns a factory that is used to display each OptionBox"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            list_item.set_child(Gtk.Label(xalign=0))

        def on_bind(_factory, list_item: Gtk.ListItem):
            label = list_item.get_child()
            option_item = list_item.get_item()
            if isinstance(label, Gtk.Label) and isinstance(option_item, OptionItem):
                label.set_text(option_item.option)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Convert the OptionItems to a list of dicts for serialization"""

        output_dict[self.dict_key] = [option_item.to_dict() for option_item in self._list_store]
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from list"""
        options_section_data: list[dict[str, Any]] | None = input_dict.get(self.dict_key)
        if options_section_data is None:
            return False

        option_items = []
        for option_data in options_section_data:
            option_item = OptionItem()
            option_item.from_dict(option_data)
            option_items.append(option_item)

        # Replace any existing in the list store with the OptionItems serialize from the dict
        self._list_store.splice(0, self._list_store.get_n_items(), option_items)

        return True

    def _append_to_list_store(self, _widget):
        self._list_store.append(OptionItem())
        self.emit("changed")

    def _remove_from_list_store(self, _widget, list_item: Gtk.ListItem):
        self._list_store.remove(list_item.get_position())
        self.emit("changed")

    def _show_menu(self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float, list_item: Gtk.ListItem):
        """Create popup menu that can be remove list box rows"""
        if gesture.get_current_button() != Gdk.BUTTON_SECONDARY:
            return

        self._remove_list_item = list_item

        click_rect = Gdk.Rectangle()
        click_rect.x = int(x)
        click_rect.y = int(y)
        self._popup_menu.set_parent(self)
        self._popup_menu.set_pointing_to(click_rect)
        self._popup_menu.popup()

    def _on_delete_row(self, action, parameter):
        if self._remove_list_item:
            list_box_row = self._remove_list_item
            self._remove_list_item = None
            self._remove_from_list_store(None, list_box_row)


class GameOptionsBox(BaseConfigListBox):
    """Stores list of Game Options UI elements"""

    def __init__(self, *, dict_key: str = "game_options", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)

        # Add a DEFAULT_ENTRY_POINT_OPTION on initialization of the game options.
        # The game options requires  an option that matches the "entry_point_option" field
        # so it is added to reduce boilerplate for the use
        option_item = OptionItem(option=DEFAULT_ENTRY_POINT_OPTION, type_id="file", label="ROM/ISO/exe file")
        self._list_store.append(option_item)


class RunnerOptionsBox(BaseConfigListBox):
    """Stores list of Runner Options UI elements"""

    def __init__(self, *, dict_key: str = "runner_options", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)


class SystemOptionsOverrideBox(BaseConfigListBox):
    """Stores list of System Options Overrides"""

    def __init__(self, *, dict_key: str = "system_options_override", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)


class BaseConfigTextBox(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._text_entry = Gtk.Entry()
        self._text_box = self._get_text_box(label, tooltip)
        self.append(self._text_box)

    def _get_text_box(self, label, tooltip=""):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_(label))
        box.append(label)

        self._text_entry.set_max_length(500)
        self._text_entry.set_tooltip_text(_(tooltip))
        self._text_entry.connect("changed", self._on_text_changed)
        box.append(self._text_entry)
        self._text_entry.set_hexpand(True)
        return box

    def _on_text_changed(self, widget):
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Convert the contents of the widget to a string for serialization"""
        output_string = ""
        if _text := self._text_entry.get_text():
            output_string = _text

        output_dict[self.dict_key] = output_string
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from string"""
        text_string: str | None = input_dict.get(self.dict_key)
        if text_string is None:
            return False
        self._text_entry.set_text(text_string)
        return True


class HumanNameBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "human_name", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Human Name"),
            tooltip=_("(Required) Human readable name for the runner"),
            **kwargs,
        )


class DescriptionBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "description", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key, label=_("Description"), tooltip=_("(Optional) Description of the runner"), **kwargs
        )


class RunnerExecutableBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "runner_executable", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Runner Executable"),
            tooltip=_("(Required) Path to the runner executable"),
            **kwargs,
        )


class FlatpakIdBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "flatpak_id", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Flatpak ID"),
            tooltip=_("(Optional) ID of flatpak app which can be used to install the runner"),
            **kwargs,
        )


class DownloadUrlBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "download_url", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Download URL"),
            tooltip=_(
                "(Optional) URL where runner can be downloaded by Lutris.\n"
                "Local Files can be specified using the file:// scheme"
            ),
            **kwargs,
        )


class EntryPointOptionBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "entry_point_option", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Entry Point Option"),
            tooltip=_(
                "(Required) Name for the primary field in the 'game_options'"
                + " that is passed to the runner arguments for execution"
            ),
            **kwargs,
        )
        self._text_entry.set_text(DEFAULT_ENTRY_POINT_OPTION)


class BaseConfigSwitchBox(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", initial_value: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._switch_entry = Gtk.Switch(active=initial_value)
        self._switch_box = self._get_switch_box(label, tooltip)
        self.append(self._switch_box)

    def _get_switch_box(self, label: str, tooltip: str = ""):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(_(label))
        box.append(label_widget)

        self._switch_entry.set_tooltip_text(_(tooltip))
        self._switch_entry.connect("notify::active", self._on_switch_active)
        box.append(self._switch_entry)
        return box

    def _on_switch_active(self, widget: Gtk.Widget, gparam):
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Convert the contents of the widget to a boolean for serialization"""
        output_dict[self.dict_key] = self._switch_entry.get_active()
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entries from a boolean"""
        switch_state: bool | None = input_dict.get(self.dict_key)
        if switch_state is None:
            return False
        self._switch_entry.set_active(switch_state)
        return True


class RunnableAloneBox(BaseConfigSwitchBox):
    def __init__(self, *, dict_key: str = "runnable_alone", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Runnable Alone"),
            tooltip=_("If set, the runner can be opened standalone in the sidebar"),
            initial_value=True,
            **kwargs,
        )


class BaseConfigGridBox(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", **kwargs):
        super().__init__(**kwargs)
        self.dict_key = dict_key
        # Keeps track of the grid previous row count
        # This to detect when a row is added to the grid
        # the grid only sends a "changed" signal with no indication
        # the the cause of the change (cell entry text changed, row added, row removed)
        self._prev_row_count = 0
        # Stores grid text entries connect handler IDs
        self.connect_handler_ids = dict[int, dict[int, int]]()

        self._grid_widget = EditableGrid(data={}, columns=("Key", "Value"))
        self._grid_box = self._get_grid_box(label, tooltip)
        self.append(self._grid_box)

    def _get_grid_box(self, label: str, tooltip: str = ""):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(_(label))
        box.append(label_widget)

        self._grid_widget.set_tooltip_text(_(tooltip))
        self._grid_widget.connect("changed", self._on_grid_changed)

        box.append(self._grid_widget)
        self._grid_widget.set_vexpand(True)
        return box

    def _on_cell_edited(self, _widget: Gtk.Widget, _row_idx: int, _col_idx: int) -> None:
        self.emit("changed")

    def _on_grid_changed(self, widget: EditableGrid) -> None:
        def on_row_added(row_idx):
            # Scroll to bottom of widget to see newest row
            if list_box_row := widget._listbox.get_row_at_index(row_idx):
                widget._listbox.select_row(list_box_row)
            child = widget.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.Frame) and isinstance(scrollable := child.get_child(), Gtk.ScrolledWindow):
                    scroll_adj = scrollable.get_vadjustment()
                    scroll_adj.set_value(scroll_adj.get_upper())
                child = child.get_next_sibling()
            for col_idx, grid_entry in enumerate(widget._rows[row_idx]):
                grid_entry.set_placeholder_text(_("<blank>"))

                self.connect_handler_ids.setdefault(row_idx, {})[col_idx] = grid_entry.connect(
                    "changed", self._on_cell_edited, row_idx, col_idx
                )

        new_row_count = len(widget._rows)
        if new_row_count != self._prev_row_count:
            prev_row_count = self._prev_row_count
            self._prev_row_count = new_row_count
            if new_row_count > prev_row_count:
                for row_idx in range(prev_row_count, new_row_count):
                    on_row_added(row_idx)

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Convert the contents of the widget to a list of dict for serialization"""
        grid_dict: dict[str, Any] = {}
        if grid_rows := self._grid_widget.get_data():
            grid_dict = dict(grid_rows)

        output_dict[self.dict_key] = grid_dict

        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from dict"""
        grid_values: dict[str, str] | list[str] | str | None = input_dict.get(self.dict_key)
        if not isinstance(grid_values, Iterable):
            return False

        _clear_editable_grid(self._grid_widget)
        if isinstance(grid_values, dict):
            for key, value in grid_values.items():
                self._grid_widget._append_row([key, value])
        elif isinstance(grid_values, list):
            for key in grid_values:
                self._grid_widget._append_row([key, key])
        else:
            key = str(grid_values)
            self._grid_widget._append_row([key, key])
        return True


class PlatformsBox(BaseConfigGridBox):
    def __init__(self, *, dict_key: str = "platforms", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Platforms"),
            tooltip=_("(Required at least 1) Platforms supported by the runner"),
            **kwargs,
        )

    def _on_cell_edited(self, widget: Gtk.Widget, row_idx: int, col_idx: int):
        """Set the second column field to the same as the first column value
        if the second column is empty and the first column is being edited
        """
        if col_idx != 0:
            super()._on_cell_edited(widget, row_idx, col_idx)

        # get list of row Gtk.entry objects
        widget = cast(Gtk.Entry, widget)
        row_entries = self._grid_widget._rows[row_idx]
        for col_entry in row_entries[1:]:
            if not col_entry.get_text():
                with widget.handler_block(self.connect_handler_ids[row_idx][col_idx]):
                    col_entry.set_text(widget.get_text().strip())
        super()._on_cell_edited(widget, row_idx, col_idx)


class EnvBox(BaseConfigGridBox):
    def __init__(self, *, dict_key="env", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Environment Variables"),
            tooltip=_("(Optional) Environment Variables to set when invoking the runner"),
            **kwargs,
        )


class BaseConfigDropDown(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", **kwargs):
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._dropdown = Gtk.DropDown(model=self._get_list_store(), factory=self._get_list_factory())
        self._dropdown_box = self._get_dropdown_box(label, tooltip)
        self.append(self._dropdown_box)

    def _get_dropdown_box(self, label: str, tooltip: str):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(_(label))

        self._dropdown.set_tooltip_text(_(tooltip))
        self._set_default_active_id()
        self._dropdown.connect("notify::selected", self._on_dropdown_changed)

        box.append(label_widget)
        box.append(self._dropdown)
        self._dropdown.set_hexpand(True)
        return box

    def _on_dropdown_changed(self, _widget: Gtk.DropDown, _pspec):
        """Action called when the selected dropdown index changes"""
        self.emit("changed")

    @staticmethod
    @abstractmethod
    def _get_list_store() -> Gio.ListStore:
        """Build a ListStore of string key to string value options for the DropDown.
        Must be overriden to allow DropDown options to be available for widget
        """
        raise NotImplementedError()

    @staticmethod
    def _get_list_factory() -> Gtk.ListItemFactory:
        """Create a factory that is taked with creating widgets for the list model
        elements stores within the dropdown
        Base implmentation must be overridden
        """
        raise NotImplementedError()

    def _set_default_active_id(self):
        """Used to set the default entry for the DropDown.
        This is optional to override, if not then will default to index 0
        """
        self._dropdown.set_selected(0)

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        """Convert the contents of the widget to a string for serialization"""
        output_string = ""
        idx = self._dropdown.get_selected()
        if idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_list_store().get_item(idx)
            if item:
                output_string = item.id

        output_dict[self.dict_key] = output_string
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from string if option is available"""
        text_string: str | None = input_dict.get(self.dict_key)
        if text_string is None:
            return False

        found_idx = None
        list_store = self._get_list_store()
        for idx in range(list_store.get_n_items()):
            store_item = list_store.get_item(idx)
            id_prop = store_item.id if store_item else None
            if id_prop is not None:
                found_idx = idx
                break

        if found_idx is None:
            return False

        self._dropdown.set_selected(found_idx)
        return True


class _WorkingDirectoryItem(GObject.Object):
    """
    Represents an entry in the working directory dropdown
    """

    desc = GObject.Property(type=str)
    id = GObject.Property(type=str)


class WorkingDirectoryBox(BaseConfigDropDown):
    def __init__(self, *, dict_key: str = "working_dir", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Working Directory"),
            tooltip=_(
                "(Optional) Default working directory when launching runner.\n"
                'Only value supported at this time "runner"\n"runner" -> Set the working directory to the directory'
                "of the runner executable"
            ),
            **kwargs,
        )

    @staticmethod
    def _get_list_store() -> Gio.ListStore:
        """Adds an entry to select "runner" working directory value
        This allows a runner to use the directory containing the runner executable if not overridden.
        """
        liststore = Gio.ListStore(item_type=_WorkingDirectoryItem)
        liststore.append(_WorkingDirectoryItem(desc=_("Don't set the default working directory"), id=""))
        liststore.append(
            _WorkingDirectoryItem(
                desc=_("Use the runner executable directory as the default working directory"), id="runner"
            )
        )

        return liststore

    @staticmethod
    def _get_list_factory() -> Gtk.ListItemFactory:
        """Returns a factory that can display the description element in the list store
        dropdown list store"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            list_item.set_child(Gtk.Label(xalign=0))

        def on_bind(_factory, list_item: Gtk.ListItem):
            label = list_item.get_child()
            option_type_item = list_item.get_item()
            if isinstance(label, Gtk.Label) and isinstance(option_type_item, _WorkingDirectoryItem):
                label.set_text(option_type_item.desc)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory


class RunnerGeneralBox(BaseRunnerConfigBox):
    """
    Box which aggregates the widgets for the runner config text and switch widgets
    """

    def __init__(self, dict_key: str = "general_settings", **kwargs) -> None:
        super().__init__(
            **kwargs,
        )
        self.set_tooltip_text(_("General Settings for configuring a runner"))

        scroll_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, margin_top=12
        )
        scrollable_window = Gtk.ScrolledWindow()
        scrollable_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrollable_window.set_size_request(480, 720)
        scrollable_window.set_child(scroll_box)

        label_widget = Label(_("General Settings"))
        scroll_box.append(label_widget)

        self._child_config_boxes: list[BaseRunnerConfigBox] = [
            HumanNameBox(),
            DescriptionBox(),
            PlatformsBox(),
            EntryPointOptionBox(),
            RunnerExecutableBox(),
            DownloadUrlBox(),
            FlatpakIdBox(),
            RunnableAloneBox(),
            EnvBox(),
            WorkingDirectoryBox(),
        ]
        for config_box in self._child_config_boxes:
            scroll_box.append(config_box)

        self.append(scrollable_window)

    def to_dict(self, output_dict: dict[str, Any]) -> bool:
        convert_no_errors = True
        for config_box in self._child_config_boxes:
            if not config_box.to_dict(output_dict):
                convert_no_errors = False

        return convert_no_errors

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        convert_no_errors = True
        for config_box in self._child_config_boxes:
            if not config_box.from_dict(input_dict):
                convert_no_errors = False

        return convert_no_errors
