from gettext import gettext as _
from typing import Any

from gi.repository import Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.widgets.common import Label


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


class RunnableAloneBox(BaseConfigSwitchBox):
    def __init__(self, *, dict_key: str = "runnable_alone", **kwargs):
        super().__init__(
            dict_key=dict_key,
            label=_("Runnable Alone"),
            tooltip=_("If set, the runner can be opened standalone in the sidebar"),
            initial_value=True,
            **kwargs,
        )
