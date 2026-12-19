from gettext import gettext as _
from typing import Any

from gi.repository import Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.widgets.common import Label
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION


class BaseConfigTextBox(BaseRunnerConfigBox):
    def __init__(self, *, dict_key: str, label: str, tooltip: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.dict_key = dict_key
        self._text_entry = Gtk.Entry()
        self._text_box = self._get_text_box(label, tooltip)
        self.append(self._text_box)

    def _get_text_box(self, label, tooltip=""):
        box = Gtk.Box(spacing=4, margin_end=10, margin_start=10)
        label = Label(_(label))
        box.append(label)

        self._text_entry.set_max_length(500)
        self._text_entry.set_tooltip_text(_(tooltip))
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
