from collections.abc import Iterable
from functools import cached_property
from gettext import gettext as _
from typing import Any, NamedTuple

from gi.repository import Gio, GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.widgets.common import Label


class KeyValueItem(GObject.Object):
    """Stores the data associated with a single row in a column view"""

    key = GObject.Property(type=str, default="", nick=_("Key"))
    value = GObject.Property(type=str, default="", nick=_("Value"))


class CellPos(NamedTuple):
    row_pos: int
    col_pos: int


SignalHandlerDict = dict[CellPos, int]
PropBindingDict = dict[CellPos, GObject.Binding]


class BaseConfigColumnView(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", item_type=KeyValueItem, **kwargs):
        super().__init__(**kwargs)
        self.dict_key = dict_key

        # Stores mapping of cell row and column position to signal handler id
        self._signal_handler_dict: SignalHandlerDict = SignalHandlerDict()
        self._prop_binding_dict: PropBindingDict = PropBindingDict()

        self._item_type: type[KeyValueItem] = item_type
        self._list_store: Gio.ListStore = Gio.ListStore(item_type=self._item_type)

        self._column_view: Gtk.ColumnView = Gtk.ColumnView()
        self.append_columns()
        self.set_selection_model()

        self._column_box = self._get_column_box(label, tooltip)
        self.append(self._column_box)

    def _get_column_box(self, label: str, tooltip: str = ""):
        hbox = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(_(label))

        view_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._column_view.set_tooltip_text(_(message=tooltip))
        self._column_view.set_show_row_separators(True)
        self._column_view.set_show_column_separators(True)

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_hexpand(True)
        self.scrolled.set_vexpand(True)
        self.scrolled.set_child(self._column_view)
        self.scrolled.set_size_request(-1, 240)

        self._add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self._add_button.set_size_request(80, -1)
        self._add_button.connect("clicked", self.append_to_list_store)
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        button_box.set_halign(Gtk.Align.END)
        button_box.append(self._add_button)
        view_box.append(self.scrolled)
        view_box.append(button_box)
        view_box.set_hexpand(True)

        self._reset_button = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        self._reset_button.add_css_class("reset-button")
        self._reset_button.set_valign(Gtk.Align.CENTER)
        self._reset_button.set_halign(Gtk.Align.CENTER)
        self._reset_button.set_margin_bottom(6)
        self._reset_button.set_has_frame(False)
        self._reset_button.set_tooltip_text(_("Clear all grid items"))
        self._reset_button.connect("clicked", self.clear_list_store)

        hbox.append(label_widget)
        hbox.append(view_box)
        hbox.append(self._reset_button)

        hbox.set_hexpand(True)

        return hbox

    def get_list_store(self) -> Gio.ListStore:
        return self._list_store

    def append_to_list_store(self, _widget):
        list_store = self.get_list_store()
        key_val_item = self._item_type()
        # Emit changed events when any property on the item type changes
        key_val_item.connect("notify", lambda _item, _prop: self.emit("changed"))
        list_store.append(key_val_item)

        columns = self._column_view.get_columns()
        key_column = columns.get_item(0)
        if key_column:
            # Scroll to the newly added row
            self._column_view.scroll_to(list_store.get_n_items() - 1, key_column, Gtk.ListScrollFlags.FOCUS)

        self.emit("changed")

    def remove_from_list_store(self, _widget, list_item: Gtk.ListItem):
        list_store = self.get_list_store()
        row_pos = list_item.get_position()
        list_store.remove(row_pos)
        self.emit("changed")

    def clear_list_store(self, _widget):
        list_store = self.get_list_store()
        list_store.remove_all()
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any], _skip_empty: bool = True) -> bool:
        """Convert the contents of the widget to a dict for serialization"""
        item_prop_names = self._item_type_property_names
        if not item_prop_names:
            return False

        model_dict: dict[str, Any] = {}
        list_store = self.get_list_store()
        row_pos = 0
        while isinstance(key_val_item := list_store.get_item(row_pos), self._item_type):
            if len(item_prop_names) == 1:
                key = key_val_item.get_property(item_prop_names[0])
                model_dict[key] = key
            else:
                key = key_val_item.get_property(item_prop_names[0])
                val = key_val_item.get_property(item_prop_names[1])
                model_dict[key] = val
            row_pos += 1

        output_dict[self.dict_key] = model_dict

        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from dict"""
        grid_values: dict[str, str] | list[str] | str | None = input_dict.get(self.dict_key)
        if not isinstance(grid_values, Iterable):
            return False

        # key, value cannot be set on the item data if it doesn't have at least 2 properties
        item_prop_names = self._item_type_property_names
        if len(item_prop_names) < 2:
            return False

        list_store = self.get_list_store()
        list_store.remove_all()
        if isinstance(grid_values, dict):
            for key, value in grid_values.items():
                item = self._item_type()
                item.set_property(item_prop_names[0], key)
                item.set_property(item_prop_names[1], value)
                list_store.append(item)
        elif isinstance(grid_values, list):
            for key in grid_values:
                item = self._item_type()
                item.set_property(item_prop_names[0], key)
                item.set_property(item_prop_names[1], key)
                list_store.append(item)
        else:
            key = str(grid_values)
            item = self._item_type()
            item.set_property(item_prop_names[0], key)
            item.set_property(item_prop_names[1], key)
            list_store.append(item)
        return True

    @cached_property
    def _item_type_properties(self) -> list[GObject.GParamSpec]:
        return self._item_type().list_properties()

    @cached_property
    def _item_type_property_names(self) -> list[str]:
        return [prop.name for prop in self._item_type_properties]

    @cached_property
    def _item_type_property_types(self) -> list[type[Any]]:
        return [prop.value_type for prop in self._item_type_properties]

    def append_columns(self):
        """Create columns for the ColumnView grid.
        Uses the GObject.property members of the GObject `self._item_type` associated
        with this class to get the list of columns
        """
        item_props = self._item_type_properties
        for col_pos, gprop in enumerate(item_props):
            column = Gtk.ColumnViewColumn(
                title=gprop.get_nick(),
                factory=self._get_column_factory(gprop, col_pos),
                sorter=None,
                expand=True,
                resizable=True,
            )
            self._column_view.append_column(column)

    def set_selection_model(self):
        """Add a sort list model that can sort the ListStore items
        for each of the column views columns that were added by append_columns()
        """
        self._selection = Gtk.NoSelection(model=self.get_list_store())
        self._column_view.set_model(self._selection)

    def _get_column_factory(self, gprop: GObject.GParamSpec, col_pos: int) -> Gtk.ListItemFactory:
        """Returns a factory that is used to display a key column"""

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.on_setup, gprop, col_pos)
        factory.connect("bind", self.on_bind, gprop, col_pos)
        factory.connect("unbind", self.on_unbind, gprop, col_pos)
        return factory

    def on_setup(self, _factory, column_cell: Gtk.ColumnViewCell, gprop: GObject.GParamSpec, col_pos: int):
        cell_entry = Gtk.Entry(xalign=0)
        cell_entry.set_placeholder_text(_("<blank>"))

        hbox = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            margin_top=2,
            margin_bottom=2,
            margin_start=6,
            margin_end=6,
        )
        hbox.append(cell_entry)
        cell_entry.set_hexpand(True)
        # Add a delete button for the last column
        last_column = (col_pos + 1) == len(self._item_type_properties)
        if last_column:
            delete_button = Gtk.Button.new_from_icon_name("list-remove-symbolic")
            delete_button.set_valign(Gtk.Align.CENTER)
            delete_button.add_css_class("reset-button")
            delete_button.set_valign(Gtk.Align.CENTER)
            delete_button.set_halign(Gtk.Align.CENTER)
            delete_button.set_has_frame(False)
            delete_button.set_tooltip_text(_("Remove this row"))
            delete_button.connect("clicked", self.remove_from_list_store, column_cell)
            hbox.append(delete_button)
        column_cell.set_child(hbox)

    def on_bind(self, _factory, column_cell: Gtk.ColumnViewCell, gprop: GObject.GParamSpec, col_pos: int):
        hbox = column_cell.get_child()
        entry = hbox.get_first_child() if hbox else None
        key_val_item = column_cell.get_item()
        if isinstance(entry, Gtk.Entry) and isinstance(key_val_item, self._item_type):
            entry.set_text(key_val_item.get_property(gprop.name))

            cell_pos = CellPos(column_cell.get_position(), col_pos)
            # Bind item type property to the entry text field to have remain in sync
            self._prop_binding_dict[cell_pos] = key_val_item.bind_property(
                gprop.name,
                entry,
                "text",
                flags=GObject.BindingFlags.BIDIRECTIONAL,
            )

    def on_unbind(self, _factory, column_cell: Gtk.ColumnViewCell, gprop: GObject.GParamSpec, col_pos: int):
        # Remove binding between the item type property and Gtk Entry
        cell_pos = CellPos(column_cell.get_position(), col_pos)
        try:
            binding = self._prop_binding_dict.pop(cell_pos)
            binding.unbind()
        except KeyError:
            pass


class PlatformsBox(BaseConfigColumnView):
    def __init__(self, *, dict_key: str = "platforms", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Platforms"),
            tooltip=_("(Required at least 1) Platforms supported by the runner"),
            **kwargs,
        )

    def on_bind(self, _factory, column_cell: Gtk.ColumnViewCell, gprop: GObject.ParamSpec, col_pos: int) -> None:
        """Override for "Platforms" ColumnView grid which splats to
        the "Key" value to remaining fiedls if they are empty.
        Effectively have the value field default to the key field
        """
        super().on_bind(_factory, column_cell, gprop, col_pos)

        hbox = column_cell.get_child()
        entry = hbox.get_first_child() if hbox else None
        if col_pos != 0 or not isinstance(entry, Gtk.Entry):
            return

        def splat_to_columns_1_to_n(_entry):
            # apply splat values from the first column to the remaining columns
            key_val_item = column_cell.get_item()
            if not isinstance(key_val_item, self._item_type):
                return

            item_prop_names = self._item_type_property_names
            if not item_prop_names:
                return
            key_val = key_val_item.get_property(item_prop_names[0])
            if not key_val:
                return
            empty_prop_values = list(filter(lambda pname: not key_val_item.get_property(pname), item_prop_names[1:]))
            if not empty_prop_values:
                return
            for value_prop_name in empty_prop_values:
                key_val_item.set_property(value_prop_name, key_val)

        cell_pos = CellPos(column_cell.get_position(), col_pos)
        self._signal_handler_dict[cell_pos] = entry.connect("activate", splat_to_columns_1_to_n)

    def on_unbind(self, _factory, column_cell: Gtk.ColumnViewCell, gprop: GObject.GParamSpec, col_pos: int):
        """Override which disconnects the activate signal"""
        cell_pos = CellPos(column_cell.get_position(), col_pos)
        try:
            handler_id = self._signal_handler_dict.pop(cell_pos)
            hbox = column_cell.get_child()
            entry = hbox.get_first_child() if hbox else None
            if isinstance(entry, Gtk.Entry):
                entry.disconnect(handler_id)
        except KeyError:
            pass

        super().on_unbind(_factory, column_cell, gprop, col_pos)


class EnvBox(BaseConfigColumnView):
    def __init__(self, *, dict_key="env", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Environment Variables"),
            tooltip=_("(Optional) Environment Variables to set when invoking the runner"),
            **kwargs,
        )
