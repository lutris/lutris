from gettext import gettext as _
from typing import Any

from gi.repository import GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_def_boxes import (
    BaseRunnerDefBox,
    IconToggleButton,
)
from lutris.gui.config.runner_config_boxes.switch_boxes import BaseConfigSwitchBox
from lutris.gui.widgets.common import Label
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION


class BaseConfigTextBox(BaseRunnerDefBox):
    value = GObject.Property(type=str, default="")

    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._text_entry = Gtk.Entry()
        _text_box = self._get_text_box(label, tooltip)
        self.append(_text_box)
        self.bind_property("value", self._text_entry, "text", GObject.BindingFlags.BIDIRECTIONAL)

    def _get_text_box(self, label, tooltip):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(label)
        box.append(label)

        self._text_entry.set_max_length(500)
        self._text_entry.set_tooltip_text(tooltip)
        self._text_entry.connect("changed", self._on_text_changed)
        box.append(self._text_entry)
        self._text_entry.set_hexpand(True)
        return box

    def _on_text_changed(self, widget):
        self.emit("changed")

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Convert the contents of the widget to a string for serialization

        :param skip_empty: Skip serializing empty text values
        """
        output_string = ""
        if _text := self._text_entry.get_text():
            output_string = _text

        if output_string or not skip_empty:
            output_dict[self.dict_key] = output_string
        return True

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Populate widget entry from string"""
        text_string: str | None = input_dict.get(self.dict_key)
        if text_string is None:
            return False
        self._text_entry.set_text(text_string)
        return True

    @classmethod
    def value_property(cls) -> str:
        return "value"


class HumanNameBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "human_name", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Human Name"),
            tooltip=_("(Required) Human readable name for the runner"),
            **kwargs,
        )


class DescriptionBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "description", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key, label=_("Description"), tooltip=_("(Optional) Description of the runner"), **kwargs
        )


class RunnerExecutableBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "runner_executable", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Runner Executable"),
            tooltip=_("(Required) Path to the runner executable"),
            **kwargs,
        )


class FlatpakIdBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "flatpak_id", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Flatpak ID"),
            tooltip=_("(Optional) ID of flatpak app which can be used to install the runner"),
            **kwargs,
        )


class DownloadUrlBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "download_url", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Download URL"),
            tooltip=_(
                "(Optional) URL where runner can be downloaded by Lutris.\n"
                "Local Files can be specified using the file:// scheme"
            ),
            **kwargs,
        )


class EntryPointOptionBox(BaseConfigTextBox):
    def __init__(self, *, dict_key: str = "entry_point_option", **kwargs) -> None:
        super().__init__(
            dict_key=dict_key,
            label=_("Entry Point Option"),
            tooltip=_(
                "(Required) Name for the primary field in the 'game_options'"
                + " that is passed to the runner arguments for execution"
            ),
            **kwargs,
        )
        self._text_entry.set_text(DEFAULT_ENTRY_POINT_OPTION)


class ConfigSwitchOrEntryWithEnableButton(BaseRunnerDefBox):
    """Combines a mutually exclusive text entry and a switch with an enabled button
    that enables the visible widget for edit

    Either the text entry is visible or the switch is visible, but never both
    """

    value = GObject.Property(type=str, default="")
    entry_visible = GObject.Property(type=bool, default=True)

    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", enabled: bool = True, **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self.entry_box = BaseConfigTextBox(dict_key=dict_key, label=label, tooltip=tooltip)
        self.switch_box = BaseConfigSwitchBox(dict_key=dict_key, label=label, tooltip=tooltip)
        self.switch_box.set_visible(not self.entry_visible)

        self.entry_box.bind_property(
            "visible",
            self.switch_box,
            "visible",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.INVERT_BOOLEAN,
        )
        self.switch_box.set_hexpand(True)

        self.enabled_button = IconToggleButton(enabled)
        self.enabled_button.bind_property("active", self.entry_box, "sensitive")
        self.enabled_button.bind_property("active", self.switch_box, "sensitive")

        self.append(self.entry_box)
        self.append(self.switch_box)
        self.append(self.enabled_button)

        FALSE_STRINGS = ["false", "no", "off", "0"]
        self.bind_property("value", self.entry_box, self.entry_box.value_property(), GObject.BindingFlags.BIDIRECTIONAL)
        # Convert the this widget string property <-> switch bool property
        self.bind_property(
            "value",
            self.switch_box,
            self.switch_box.value_property(),
            GObject.BindingFlags.BIDIRECTIONAL,
            lambda _binding, src_value: src_value.lower() not in FALSE_STRINGS,
            lambda _binding, switch_value: str(switch_value),
        )

        # Sets the visibility state of the entry box to the inverse of the switch box
        self.entry_box.bind_property("visible", self.switch_box, "visible", GObject.BindingFlags.INVERT_BOOLEAN)
        # The wrapper box entry visible property is used to update both the entry box and switch box
        self.bind_property(
            "entry_visible",
            self.entry_box,
            "visible",
            GObject.BindingFlags.DEFAULT,
        )

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        """Delegate serialization to a dictionary based on the visibility of entry
        or switch widget"""

        # Skip serialization when the widget isn't enabled
        if not self.enabled_button.get_active():
            return True

        if self.entry_box.get_visible():
            return self.entry_box.to_dict(output_dict, skip_empty)
        else:
            return self.switch_box.to_dict(output_dict, skip_empty)

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        """Initializes the entry or switch widget based on the values of the dictionary"""

        dict_value = input_dict.get(self.entry_box.dict_key)
        if not dict_value:
            return False

        if isinstance(dict_value, bool):
            self.switch_box.set_visible(True)
            return self.switch_box.from_dict(input_dict)
        else:
            self.entry_box.set_visible(True)
            return self.entry_box.from_dict(input_dict)

    @classmethod
    def value_property(cls) -> str:
        return "value"
