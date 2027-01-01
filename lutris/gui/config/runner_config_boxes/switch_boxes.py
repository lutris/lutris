from gettext import gettext as _
from typing import Any

from gi.repository import GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_def_boxes import BaseDefWithEnableButton, BaseRunnerDefBox
from lutris.gui.widgets.common import Label


class BaseConfigSwitchBox(BaseRunnerDefBox):
    value = GObject.Property(type=bool, default=False)

    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", initial_value: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._switch_entry = Gtk.Switch(active=initial_value)
        self._switch_box = self._get_switch_box(label, tooltip)
        self.append(self._switch_box)
        self.bind_property("value", self._switch_entry, "active", GObject.BindingFlags.BIDIRECTIONAL)

    def _get_switch_box(self, label: str, tooltip: str = ""):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label_widget = Label(label)
        box.append(label_widget)

        self._switch_entry.set_tooltip_text(tooltip)
        self._switch_entry.connect("notify::active", self._on_switch_active)
        box.append(self._switch_entry)
        return box

    def _on_switch_active(self, widget: Gtk.Widget, gparam):
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any], _skip_empty: bool = True) -> bool:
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

    @classmethod
    def value_property(cls) -> str:
        return "value"


class RunnableAloneBox(BaseConfigSwitchBox):
    def __init__(self, *, dict_key: str = "runnable_alone", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Runnable Alone"),
            tooltip=_("If set, the runner can be opened standalone in the sidebar"),
            initial_value=True,
            **kwargs,
        )


class ConfigSwitchWithEnableButton(BaseDefWithEnableButton):
    """Combines a switch button with another switch that enables the first button"""

    value = GObject.Property(type=bool, default=False)

    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", enabled: bool = True, **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=label,
            tooltip=tooltip,
            enabled=enabled,
            config_box_type=BaseConfigSwitchBox,
            **kwargs,
        )
        self.bind_property(
            "value", self.config_box, self.config_box.value_property(), GObject.BindingFlags.BIDIRECTIONAL
        )

    @classmethod
    def value_property(cls) -> str:
        return "value"
