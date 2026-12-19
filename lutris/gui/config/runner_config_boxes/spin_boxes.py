from sys import float_info
from typing import Any

from gi.repository import GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_def_boxes import BaseRunnerDefBox
from lutris.gui.widgets.common import Label


class BaseConfigSpinButtonBox(BaseRunnerDefBox):
    value = GObject.Property(type=float, default=0)

    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", initial_value: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._spin_button = Gtk.SpinButton()
        _spin_button_box = self._get_spin_button_box(label, tooltip)
        self.append(_spin_button_box)
        self.bind_property("value", self._spin_button, "value", GObject.BindingFlags.BIDIRECTIONAL)

    def _get_spin_button_box(self, label: str, tooltip: str = ""):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(label)

        adjustment = Gtk.Adjustment(value=0.0, lower=-float_info.max, upper=float_info.max, step_increment=1)
        self._spin_button.set_adjustment(adjustment)
        self._spin_button.set_tooltip_text(tooltip)
        self._spin_button.connect("changed", self._on_spin_button_changed)
        self._spin_button.set_hexpand(True)

        box.append(label_widget)
        box.append(self._spin_button)
        return box

    def _on_spin_button_changed(self, widget: Gtk.Widget):
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any], _skip_empty: bool = True) -> bool:
        """Convert the contents of the widget to a boolean for serialization"""
        output_dict[self.dict_key] = self._spin_button.get_value()
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entries from a boolean"""
        dict_value = input_dict.get(self.dict_key)
        if not dict_value:
            return False
        try:
            spin_value = float(dict_value)
        except Exception:
            spin_value = float(0)
        self._spin_button.set_value(spin_value)
        return True

    @classmethod
    def value_property(cls) -> str:
        return "value"
