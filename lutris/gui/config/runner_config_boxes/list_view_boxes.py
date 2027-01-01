from gettext import gettext as _
from typing import Any

from gi.repository import Gio, GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_def_boxes import BaseRunnerDefBox
from lutris.gui.config.runner_config_boxes.option_config_boxes import OptionItem, OptionView
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION


class BaseConfigListBox(BaseRunnerDefBox):
    value = GObject.Property(type=Gio.ListStore)

    def __init__(self, data, *, dict_key: str, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)

        self.dict_key = dict_key
        self._bindings: list[GObject.Binding] = []
        self._buttons = []
        self._add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self._buttons.append(self._add_button)
        self._add_button.connect("clicked", self._append_to_list_store)

        self.value = Gio.ListStore(item_type=OptionItem)
        selection = Gtk.NoSelection(model=self.value)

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

    def _get_option_factory(self) -> Gtk.ListItemFactory:
        """Returns a factory that is used to display each OptionBox"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            delete_button = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
            delete_button.set_size_request(80, -1)
            delete_button.connect("clicked", self._remove_from_list_store, list_item)

            button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            button_box.set_halign(Gtk.Align.END)
            button_box.append(delete_button)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

            option_box = OptionView()
            expander = Gtk.Expander()
            expander.set_expanded(True)
            expander.set_child(option_box)
            option_box.bind_option_name(expander, "label")
            vbox.append(expander)
            expander.set_hexpand(True)
            expander.set_vexpand(True)
            vbox.append(button_box)

            list_item.set_child(vbox)

        def on_bind(_factory, list_item: Gtk.ListItem):
            hbox = list_item.get_child()
            expander = hbox.get_first_child() if hbox else None
            option_box = expander.get_child() if isinstance(expander, Gtk.Expander) else None
            option_item = list_item.get_item()
            if isinstance(option_box, OptionView) and isinstance(option_item, OptionItem):
                self._bindings = option_box.bind_option_item(option_item)

        def on_unbind(_factory, list_item: Gtk.ListItem):
            hbox = list_item.get_child()
            expander = hbox.get_first_child() if hbox else None
            option_box = expander.get_child() if isinstance(expander, Gtk.Expander) else None
            option_item = list_item.get_item()
            if isinstance(option_box, OptionView) and isinstance(option_item, OptionItem):
                option_box.unbind_option_item(option_item, self._bindings)
                self._bindings.clear()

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

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Convert the OptionItem list to a list of dicts for serialization"""

        if skip_empty and not self.value.get_n_items():
            return True

        output_dict[self.dict_key] = [
            option_item.to_dict() for option_item in self.value if isinstance(option_item, OptionItem)
        ]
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
        self.value.splice(0, self.value.get_n_items(), option_items)

        return True

    def _append_to_list_store(self, _widget):
        self.value.append(OptionItem())
        self.emit("changed")

    def _remove_from_list_store(self, _widget, list_item: Gtk.ListItem):
        self.value.remove(list_item.get_position())
        self.emit("changed")

    @classmethod
    def value_property(cls) -> str:
        return "value"


class GameOptionsBox(BaseConfigListBox):
    """Stores list of Game Options UI elements"""

    def __init__(self, *, dict_key: str = "game_options", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)

        # Add a DEFAULT_ENTRY_POINT_OPTION on initialization of the game options.
        # The game options requires  an option that matches the "entry_point_option" field
        # so it is added to reduce boilerplate for the use
        option_item = OptionItem(option=DEFAULT_ENTRY_POINT_OPTION, type_id="file", label=_("ROM/ISO/exe file"))
        self.value.append(option_item)


class RunnerOptionsBox(BaseConfigListBox):
    """Stores list of Runner Options UI elements"""

    def __init__(self, *, dict_key: str = "runner_options", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)


class SystemOptionsOverrideBox(BaseConfigListBox):
    """Stores list of System Options Overrides"""

    def __init__(self, *, dict_key: str = "system_options_override", **kwargs) -> None:
        super().__init__(data={}, dict_key=dict_key, **kwargs)
