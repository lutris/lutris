from abc import abstractmethod
from gettext import gettext as _
from typing import Any

from gi.repository import Gio, GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.widgets.common import Label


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

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Convert the contents of the widget to a string for serialization"""
        output_string = ""
        idx = self._dropdown.get_selected()
        if idx != Gtk.INVALID_LIST_POSITION:
            item = self._get_list_store().get_item(idx)
            if item:
                output_string = item.id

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
            store_item = list_store.get_item(idx)
            id_prop = store_item.id if store_item else None
            if id_prop is not None:
                found_idx = idx
                break

        if found_idx is None:
            return False

        self._dropdown.set_selected(found_idx)
        return True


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
            **kwargs,
        )

    @staticmethod
    def _get_list_store() -> Gio.ListStore:
        """Adds an entry to select "runner" working directory value
        This allows a runner to use the directory containing the runner executable if not overridden.
        """
        liststore = Gio.ListStore(item_type=WorkingDirectoryItem)
        liststore.append(WorkingDirectoryItem(desc=_("Don't set the default working directory"), id=""))
        liststore.append(
            WorkingDirectoryItem(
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
            if isinstance(label, Gtk.Label) and isinstance(option_type_item, WorkingDirectoryItem):
                label.set_text(option_type_item.desc)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory
