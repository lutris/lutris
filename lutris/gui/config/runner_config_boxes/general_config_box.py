from gettext import gettext as _
from typing import Any

from gi.repository import Gtk

from lutris.gui.config.runner_config_boxes.base_def_boxes import BaseRunnerDefBox
from lutris.gui.config.runner_config_boxes.column_view_boxes import EnvBox, PlatformsBox
from lutris.gui.config.runner_config_boxes.dropdown_boxes import WorkingDirectoryBox
from lutris.gui.config.runner_config_boxes.entry_boxes import (
    DescriptionBox,
    DownloadUrlBox,
    EntryPointOptionBox,
    FlatpakIdBox,
    HumanNameBox,
    RunnerExecutableBox,
)
from lutris.gui.config.runner_config_boxes.switch_boxes import RunnableAloneBox
from lutris.gui.widgets.common import Label


class RunnerGeneralBox(BaseRunnerDefBox):
    """
    Box which aggregates the widgets for the runner config text and switch widgets
    """

    def __init__(self, dict_key: str = "general_settings", **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)
        self.set_tooltip_text(_("General Settings for configuring a runner"))

        scroll_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, margin_top=12
        )
        scrollable_window = Gtk.ScrolledWindow()
        scrollable_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrollable_window.set_size_request(480, 720)
        scrollable_window.set_child(scroll_box)

        label_widget = Label(_("General Settings"))
        scroll_box.append(label_widget)

        self._child_config_boxes: list[BaseRunnerDefBox] = [
            HumanNameBox(),
            DescriptionBox(),
            PlatformsBox(),
            EntryPointOptionBox(),
            RunnerExecutableBox(),
            DownloadUrlBox(),
            FlatpakIdBox(),
            RunnableAloneBox(),
            EnvBox(),
            WorkingDirectoryBox(),
        ]
        for config_box in self._child_config_boxes:
            scroll_box.append(config_box)

        self.append(scrollable_window)

    def to_dict(self, output_dict: dict[str, Any], skip_empty: bool = True) -> bool:
        convert_no_errors = True
        for config_box in self._child_config_boxes:
            if not config_box.to_dict(output_dict, skip_empty):
                convert_no_errors = False

        return convert_no_errors

    def from_dict(self, input_dict: dict[str, Any]) -> bool:
        convert_no_errors = True
        for config_box in self._child_config_boxes:
            if not config_box.from_dict(input_dict):
                convert_no_errors = False

        return convert_no_errors
