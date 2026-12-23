from functools import cached_property
from gettext import gettext as _
from typing import Any, Sequence

from gi.repository import Gio, GObject, Gtk

from lutris.exceptions import LutrisError
from lutris.gui.config.runner_config_boxes.base_def_boxes import BaseRunnerDefBox
from lutris.gui.widgets.common import Label


class InvalidDropDownItemError(LutrisError):
    """Raised if the Config DropDown is being configured with an invalid type"""


class BaseConfigDropDown(BaseRunnerDefBox):
    """Builds a dropdown box using a GObject with 2 properties"""

    __gsignals__ = {
        "selected-item-changed": (GObject.SIGNAL_RUN_FIRST, None, (GObject.TYPE_PYOBJECT, GObject.TYPE_PYOBJECT))
    }

    value = GObject.Property(type=str)

    def __init__(
        self,
        *,
        dict_key: str,
        label: str,
        item_type: type[GObject.Object],
        tooltip: str = "",
        initial_items: Sequence[GObject.Object] | None = None,
        **kwargs,
    ):
        """
        Initializes the Drop down list store
        :param item_type: must be a GObject.Object derived class with exactly 2 properties
        """
        super().__init__(**kwargs)
        self._item_type = item_type
        if issubclass(self._item_type, GObject.Object) and len(self._item_type_properties) != 2:
            raise InvalidDropDownItemError(
                _('item_type parameter be derived from class "%s" with exactly 2 properties\nProperties are %s')
                % (GObject.Object.__name__, self._item_type_properties),
            )
        self.dict_key = dict_key
        self.list_store = Gio.ListStore(item_type=self._item_type)
        if initial_items:
            self.list_store.splice(0, 0, initial_items)

        self.dropdown = Gtk.DropDown(model=self._get_list_store(), factory=self._get_list_factory())

        self.bind_property(
            "value",
            self.dropdown,
            "selected",
            GObject.BindingFlags.BIDIRECTIONAL,
            self.transform_to,
            self.transform_from,
        )
        _dropdown_box = self._get_dropdown_box(label, tooltip)
        self.append(_dropdown_box)

    def _get_dropdown_box(self, label: str, tooltip: str):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(label)

        self.dropdown.set_tooltip_text(tooltip)
        self.dropdown.set_selected(0)

        box.append(label_widget)
        box.append(self.dropdown)
        self.dropdown.set_hexpand(True)
        return box

    def transform_to(self, _binding, src_value):
        value_prop = self._item_type_properties[1]
        for idx, item in enumerate(self.list_store):
            value = item.get_property(value_prop.name)
            if value and value == src_value:
                return idx
        return None

    def transform_from(self, _binding, selected_idx: int):
        value_prop = self._item_type_properties[1]
        item = self.list_store.get_item(selected_idx)
        if not item:
            return None
        value = item.get_property(value_prop.name)
        return value

    @cached_property
    def _item_type_properties(self) -> list[GObject.GParamSpec]:
        return self._item_type().list_properties()

    def _get_list_store(self) -> Gio.ListStore:
        """Retrieves a ListStore of key-value pairs for the DropDown."""
        return self.list_store

    def _get_list_factory(self) -> Gtk.ListItemFactory:
        """Create a factory that is tasked with creating widgets for the list store"""

        def on_setup(_factory, list_item: Gtk.ListItem):
            list_item.set_child(Gtk.Label(xalign=0))

        def on_bind(_factory, list_item: Gtk.ListItem):
            label = list_item.get_child()
            item = list_item.get_item()
            if isinstance(label, Gtk.Label) and isinstance(item, self._item_type):
                label_prop = self._item_type_properties[0]
                label.set_text(item.get_property(label_prop.name))

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory

    def set_selected(self, pos):
        """Used to set the entry for the DropDown.
        This is optional to override, if not then will default to index 0
        """
        self.dropdown.set_selected(pos)

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Convert the contents of the widget to a string for serialization"""
        output_string = ""
        idx = self.dropdown.get_selected()
        if idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_list_store().get_item(idx)
            if isinstance(item, self._item_type):
                value_prop = self._item_type_properties[1]
                output_string = item.get_property(value_prop.name)

        if output_string or not skip_empty:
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
            item = list_store.get_item(idx)
            if not isinstance(item, self._item_type):
                continue

            value_prop = self._item_type_properties[1]
            value = item.get_property(value_prop.name)
            if value == text_string:
                found_idx = idx
                break

        if found_idx is None:
            return False

        self.dropdown.set_selected(found_idx)
        return True

    @classmethod
    def value_property(cls) -> str:
        return "value"


class WorkingDirectoryItem(GObject.Object):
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
            item_type=WorkingDirectoryItem,
            initial_items=[
                WorkingDirectoryItem(desc=_("Don't set the default working directory"), id=""),
                WorkingDirectoryItem(
                    desc=_("Use the runner executable directory as the default working directory"), id="runner"
                ),
            ],
            **kwargs,
        )
