from gettext import gettext as _
from typing import Any

from gi.repository import Gdk, Gio, Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.config.runner_config_boxes.option_config_boxes import OptionItem, OptionView
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION


class BaseConfigListBox(BaseRunnerConfigBox):
    def __init__(self, data, *, dict_key: str, **kwargs):
        super().__init__(**kwargs)

        self.dict_key = dict_key
        self._buttons = []
        self._add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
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
            delete_button.set_size_request(80, -1)
            delete_button.connect("clicked", self._remove_from_list_store, list_item)

            button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            button_box.set_halign(Gtk.Align.END)
            button_box.append(delete_button)

            # Used to handle the button pressed for the OptionBox widgets
            click_gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            click_gesture.connect("pressed", self._show_menu, list_item)

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

            option_box = OptionView()
            expander = Gtk.Expander()
            expander.set_expanded(True)
            expander.set_child(option_box)
            expander.add_controller(click_gesture)

            def on_option_name_changed(option_name_widget):
                expander.set_label(option_name_widget.get_text())

            option_box.connect_option_name_changed(on_option_name_changed)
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

    def to_dict(self, output_dict: dict[str, Any], _skip_empty: bool = True) -> bool:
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
