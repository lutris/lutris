from gettext import gettext as _
from typing import Any

from gi.repository import Gio, GObject, Gtk

from lutris.gui.config.runner_config_boxes.column_view_boxes import BaseConfigColumnView, KeyValueItem
from lutris.gui.config.runner_config_boxes.dropdown_boxes import BaseConfigDropDown
from lutris.gui.config.runner_config_boxes.entry_boxes import BaseConfigTextBox, ConfigSwitchOrEntryWithEnableButton
from lutris.gui.config.runner_config_boxes.spin_boxes import BaseConfigSpinButtonBox
from lutris.gui.config.runner_config_boxes.switch_boxes import ConfigSwitchWithEnableButton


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
    OptionTypeItem(id="choice", desc=_("Dropdown Box")),
    OptionTypeItem(id="choice_with_entry", desc=_("Dropdown Box with Text Field")),
    OptionTypeItem(id="choice_with_search", desc=_("Dropdown Box with filtering")),
    OptionTypeItem(id="file", desc=_("File Chooser with Text Field")),
    OptionTypeItem(id="multiple_file", desc=_("Multi File Chooser")),
    OptionTypeItem(id="directory", desc=_("Directory Chooser")),
    OptionTypeItem(id="mapping", desc=_("Editable Grid (Key -> Value map)")),
    OptionTypeItem(id="command_line", desc=_("File Chooser with text entry and shell quoting")),
]
CHOICE_WIDGET_TYPES = {"choice", "choice_with_entry", "choice_with_search"}
RANGE_WIDGET_TYPES = {
    "range",
}
DEFAULT_WIDGET_TYPE = "string"


class OptionItem(GObject.Object):
    """Represents runner definition option item

    It holds the fields needed to create widgets for the option
    """

    option: GObject.Property = GObject.Property(type=str, default="")
    type_id: GObject.Property = GObject.Property(type=str, default=DEFAULT_WIDGET_TYPE)
    section: GObject.Property = GObject.Property(type=str, default="")
    label: GObject.Property = GObject.Property(type=str, default="")
    argument: GObject.Property = GObject.Property(type=str, default="")
    help: GObject.Property = GObject.Property(type=str, default="")
    default: GObject.Property = GObject.Property(type=str, default="")
    advanced: GObject.Property = GObject.Property(type=bool, default=False)
    choices: GObject.Property = GObject.Property(type=Gio.ListStore)
    min: GObject.Property = GObject.Property(type=float, default=0)
    max: GObject.Property = GObject.Property(type=float, default=0)
    visible: GObject.Property = GObject.Property(type=bool, default=True)
    conditional_on: GObject.Property = GObject.Property(type=str, default="")
    warn_if_non_writable_parent: GObject.Property = GObject.Property(type=bool, default=False)

    # Helper members used to determine if certain fiedls should be serialized
    serialize_default: GObject.Property = GObject.Property(type=bool, default=True)
    serialize_advanced: GObject.Property = GObject.Property(type=bool, default=False)
    serialize_visible: GObject.Property = GObject.Property(type=bool, default=False)
    serialize_warn_if_non_writable_parent: GObject.Property = GObject.Property(type=bool, default=False)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.choices = Gio.ListStore(item_type=KeyValueItem)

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
                FALSE_STRINGS = ["false", "no", "off", "0"]
                options_dict["default"] = bool(self.default.lower() not in FALSE_STRINGS)

        # Editable Grid should return a list of tuples of size 2
        if self.type_id in CHOICE_WIDGET_TYPES:
            options_dict["choices"] = {
                choice.key: choice.value for choice in self.choices if isinstance(choice, KeyValueItem)
            }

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
        choice_list = []
        if isinstance(choices, dict):
            for key, value in choices.items():
                choice_list.append(KeyValueItem(key=key, value=value))
        elif isinstance(choices, list):
            for choice in choices:
                # Add each choice array element that has exactly 2 entries
                if isinstance(choice, list) and len(choice) == 2:
                    choice_list.append(KeyValueItem(key=choice[0], value=choice[1]))
        self.choices.splice(0, self.choices.get_n_items(), choice_list)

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

    def __init__(self, **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)

        self.create_widgets()
        self.organize_widgets()
        self.connect_changed_signals()

    def create_widgets(self):
        spacing_params = dict(spacing=4, margin_start=10, margin_end=10)
        # Text entries
        self._option_box = BaseConfigTextBox(
            dict_key="option", label=_("Option"), tooltip=_("Name of option to set for field"), **spacing_params
        )
        self._section_box = BaseConfigTextBox(
            dict_key="section",
            label=_("Section"),
            tooltip=_("Creates frame box around option if non-empty"),
            **spacing_params,
        )
        self._label_box = BaseConfigTextBox(
            dict_key="label", label=_("Label"), tooltip=_("Human readable label for option"), **spacing_params
        )
        self._argument_box = BaseConfigTextBox(
            dict_key="argument",
            label=_("Argument"),
            tooltip=_("Argument key provided with launching the game when option has a value"),
            **spacing_params,
        )
        self._help_box = BaseConfigTextBox(
            dict_key="help",
            label=_("Help"),
            tooltip=_("Help text provided when hovering above the option"),
            **spacing_params,
        )
        self._conditional_on_box = BaseConfigTextBox(
            dict_key="conditional_on",
            label=_("Conditional On"),
            tooltip=_(
                "Enables this control based on the boolean value of the referenced option in this field."
                " If the referenced option doesn't exist, the control will be disabled"
            ),
            **spacing_params,
        )

        # "type" dropdown
        self._type_dropdown = BaseConfigDropDown(
            dict_key="type",
            label=_("Type"),
            tooltip=_("Select the type of UI widget used for setting this option"),
            item_type=OptionTypeItem,
            initial_items=WIDGET_TYPE_MODEL,
            **spacing_params,
        )

        # column views
        self._choice_grid = BaseConfigColumnView(
            dict_key="choices",
            label=_("Choices"),
            tooltip=_(
                "List of entries that are available in a drop down for this option.\n"
                "The key is the description, the value is what the option will be set to"
            ),
            spacing=spacing_params["spacing"],
            margin_start=spacing_params["margin_start"],
            margin_end=spacing_params["margin_end"],
        )

        # text entry (with enabled button)
        self._default_box = ConfigSwitchOrEntryWithEnableButton(
            dict_key="default",
            label=_("Default"),
            tooltip=_("Default value for this option"),
            spacing=spacing_params["spacing"],
            margin_start=spacing_params["margin_start"],
            margin_end=spacing_params["margin_end"],
            enabled=False,
        )

        # switch buttons
        self._advanced_box = ConfigSwitchWithEnableButton(
            dict_key="advanced",
            label=_("Advanced"),
            tooltip=_("If set, the option is only shown when the Advanced setting is active"),
            enabled=False,
            **spacing_params,
        )

        self._visible_box = ConfigSwitchWithEnableButton(
            dict_key="visible",
            label=_("Visible"),
            tooltip=_("If set, option will be visible in the runner configuration window"),
            enabled=False,
            **spacing_params,
        )

        self._warn_if_non_writable_parent_box = ConfigSwitchWithEnableButton(
            dict_key="warn_if_non_writable_parent",
            label=_("Warn if non-writable file directory"),
            tooltip=_("Triggers a warning if the parent directory for a File Chooser option is not writable"),
            enabled=False,
            **spacing_params,
        )

        # spin buttons
        self._min_box = BaseConfigSpinButtonBox(
            dict_key="min",
            label=_("Min"),
            tooltip=_("Set minimum value for a Spin Box. Only applicable when the option type is 'range'"),
            spacing=spacing_params["spacing"],
            margin_start=spacing_params["margin_start"],
            margin_end=spacing_params["margin_end"],
        )
        self._max_box = BaseConfigSpinButtonBox(
            dict_key="max",
            label=_("Max"),
            tooltip=_("Set maximum value for a Spin Box. Only applicable when the option type is 'range'"),
            spacing=spacing_params["spacing"],
            margin_start=spacing_params["margin_start"],
            margin_end=spacing_params["margin_end"],
        )

    def organize_widgets(self):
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
        self.append(self._type_dropdown)
        self._type_dropdown.set_margin_top(MARGIN_TOP)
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
        self._warn_if_non_writable_parent_box.set_margin_top(MARGIN_TOP)

    def connect_changed_signals(self):
        self._option_box.connect("changed", lambda _widget: self.emit("changed"))
        self._label_box.connect("changed", lambda _widget: self.emit("changed"))
        self._section_box.connect("changed", lambda _widget: self.emit("changed"))
        self._argument_box.connect("changed", lambda _widget: self.emit("changed"))
        self._help_box.connect("changed", lambda _widget: self.emit("changed"))
        self._type_dropdown.connect("changed", lambda _widget: self.emit("changed"))
        self._default_box.connect("changed", lambda _widget: self.emit("changed"))
        self._choice_grid.connect("changed", lambda _widget: self.emit("changed"))
        self._min_box.connect("changed", lambda _widget: self.emit("changed"))
        self._max_box.connect("changed", lambda _widget: self.emit("changed"))
        self._advanced_box.connect("changed", lambda _widget: self.emit("changed"))
        self._visible_box.connect("changed", lambda _widget: self.emit("changed"))
        self._conditional_on_box.connect("changed", lambda _widget: self.emit("changed"))
        self._warn_if_non_writable_parent_box.connect("changed", lambda _widget: self.emit("changed"))

    def bind_option_item(self, option_item: OptionItem) -> list[GObject.Binding]:
        bindings = []

        bind_item_list: list[tuple[Any, Any, Any, Any]] = [
            (self._option_box, "option", None, None),
            (self._section_box, "section", None, None),
            (self._label_box, "label", None, None),
            (self._argument_box, "argument", None, None),
            (self._help_box, "help", None, None),
            (self._conditional_on_box, "conditional_on", None, None),
            (self._min_box, "min", None, None),
            (self._max_box, "max", None, None),
            (self._advanced_box, "advanced", None, None),
            (self._visible_box, "visible", None, None),
            (self._warn_if_non_writable_parent_box, "warn_if_non_writable_parent", None, None),
            (self._type_dropdown, "type_id", None, None),
            (self._choice_grid, "choices", None, None),
            (self._default_box, "default", None, None),
        ]
        for box, prop_name, transform_to, transform_from in bind_item_list:
            bindings.append(
                option_item.bind_property(
                    prop_name,
                    box,
                    box.value_property(),
                    GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
                    transform_to,
                    transform_from,
                )
            )

        self._choice_grid.value = option_item.choices

        # Set the serialize state if the enabled buttons are active
        bindings.append(
            option_item.bind_property(
                "serialize_default",
                self._default_box.enabled_button,
                "active",
                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
            )
        )
        for box, prop in [
            (self._advanced_box, "serialize_advanced"),
            (self._visible_box, "serialize_visible"),
            (self._warn_if_non_writable_parent_box, "serialize_warn_if_non_writable_parent"),
        ]:
            bindings.append(
                option_item.bind_property(
                    prop,
                    box.enabled_button,
                    "active",
                    GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
                )
            )

        # bind the "type" drop down selected-item property to the min, max and choice grid widgets
        self._type_dropdown.bind_property(
            "value",
            self._choice_grid,
            "visible",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, new_type: new_type in RANGE_WIDGET_TYPES,
        )
        self._type_dropdown.bind_property(
            "value",
            self._min_box,
            "visible",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, new_type: new_type in RANGE_WIDGET_TYPES,
        )

        self._type_dropdown.bind_property(
            "value",
            self._choice_grid,
            "visible",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, new_type: new_type in CHOICE_WIDGET_TYPES,
        )

        # Use the "entry_visible" property to toggle between entry and switch visibility
        self._type_dropdown.bind_property(
            "value",
            self._default_box,
            "entry_visible",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, new_type: new_type != "bool",
        )

        return bindings

    def unbind_option_item(self, option_item: OptionItem, bindings: list[GObject.Binding]):
        for binding in bindings:
            binding.unbind()

    def bind_option_name(self, target, prop_name):
        """Supply a callable to connect to the changed event of the Option field
        This can be used by an expander or label to update its text as the option is modified
        """
        self._option_box._text_entry.bind_property("text", target, prop_name)
