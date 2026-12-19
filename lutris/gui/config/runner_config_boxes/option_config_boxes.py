from gettext import gettext as _
from sys import float_info
from typing import Any

from gi.repository import Gio, GObject, Gtk

from lutris.gui.config.runner_config_boxes.column_view_boxes import BaseConfigColumnView, KeyValueItem
from lutris.gui.widgets.common import Label


class OptionTypeItem(GObject.Object):
    """Represents one item in the option type dropdown menu

    It holds the name of the type used to create an option widget
    description of the type
    """

    desc = GObject.Property(type=str, default="")
    id = GObject.Property(type=str, default="")


WIDGET_TYPE_MODEL: list[OptionTypeItem] = [
    OptionTypeItem(desc=_("Select a type for the option field"), id=""),
    OptionTypeItem(id="label", desc=_("UI label")),
    OptionTypeItem(id="string", desc=_("Text Field")),
    OptionTypeItem(id="bool", desc=_("Switch")),
    OptionTypeItem(id="range", desc=_("Spin Box")),
    OptionTypeItem(id="choice", desc=_("Combo Box")),
    OptionTypeItem(id="choice_with_entry", desc=_("Combo Box with text entry")),
    OptionTypeItem(id="choice_with_search", desc=_("Combo Box with filtering")),
    OptionTypeItem(id="file", desc=_("File Chooser with Text Entry")),
    OptionTypeItem(id="multiple_file", desc=_("Multi File Chooser")),
    OptionTypeItem(id="directory", desc=_("Directory Chooser")),
    OptionTypeItem(id="mapping", desc=_("Editable Grid (Key -> Value map)")),
    OptionTypeItem(id="command_line", desc=_("File Chooser with text entry and shell quoting")),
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
    Encapsulates the widgets used for creating a single option entry for the widget generator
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

        self._choice_grid = BaseConfigColumnView(dict_key="choices", label=_("Choices"))
        self._choice_grid.connect("changed", self._on_choices_changed)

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

        MARGIN_TOP = 12
        self.append(self._option_box)
        self._option_box.set_margin_top(MARGIN_TOP)
        self.append(self._label_box)
        self._label_box.set_margin_top(MARGIN_TOP)
        self.append(self._section_box)
        self._section_box.set_margin_top(MARGIN_TOP)
        self.append(self._argument_box)
        self._argument_box.set_margin_top(MARGIN_TOP)
        self.append(self._help_box)
        self._help_box.set_margin_top(MARGIN_TOP)
        self.append(self._type_box)
        self._type_box.set_margin_top(MARGIN_TOP)
        self.append(self._default_box)
        self._default_box.set_margin_top(MARGIN_TOP)
        self.append(self._choice_grid)
        self._choice_grid.set_margin_top(MARGIN_TOP)
        self.append(self._min_box)
        self._min_box.set_margin_top(MARGIN_TOP)
        self.append(self._max_box)
        self._max_box.set_margin_top(MARGIN_TOP)
        self.append(self._advanced_box)
        self._advanced_box.set_margin_top(MARGIN_TOP)
        self.append(self._visible_box)
        self._visible_box.set_margin_top(MARGIN_TOP)
        self.append(self._conditional_on_box)
        self._conditional_on_box.set_margin_top(MARGIN_TOP)
        self.append(self._warn_if_non_writable_parent_box)
        self._conditional_on_box.set_margin_top(MARGIN_TOP)

        self.update_widgets()

    @staticmethod
    def _get_type_list_store():
        """Build a ListStore with available types."""
        type_list_store = Gio.ListStore(item_type=OptionTypeItem)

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
            if isinstance(label, Gtk.Label) and isinstance(option_type_item, OptionTypeItem):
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
        if (choice_list_store := self._choice_grid.get_list_store()) and type_id in CHOICE_WIDGET_TYPES:
            option_item.choices = []
            row_pos = 0
            while isinstance(key_val_item := choice_list_store.get_item(row_pos), KeyValueItem):
                option_item.choices.append((key_val_item.key, key_val_item.value))
                row_pos += 1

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

        choice_list_store = self._choice_grid.get_list_store()
        choice_list_store.remove_all()

        for choice in option_item.choices:
            choice_list_store.append(KeyValueItem(key=choice[0], value=choice[1]))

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

    def _update_choices_visibility(self):
        if not (self._choice_grid and self._type_dropdown):
            return

        type_idx = self._type_dropdown.get_selected()
        type_id = ""
        if type_idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_type_list_store().get_item(type_idx)
            if item:
                type_id = item.id

        if type_id in CHOICE_WIDGET_TYPES:
            self._choice_grid.set_visible(True)
        else:
            self._choice_grid.set_visible(False)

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
