import json
from collections.abc import Callable
from enum import Enum
from gettext import gettext as _
from pathlib import Path
from typing import Any, Type

from gi.repository import GObject, Gtk

from lutris.gui.config.runner_config_boxes.base_config_box import BaseRunnerConfigBox
from lutris.gui.config.runner_config_boxes.general_config_box import RunnerGeneralBox
from lutris.gui.config.runner_config_boxes.list_view_boxes import (
    GameOptionsBox,
    RunnerOptionsBox,
    SystemOptionsOverrideBox,
)
from lutris.gui.dialogs import ErrorDialog, QuestionDialog, SavableModelessDialog
from lutris.gui.widgets.common import KeyValueDropDown, Label
from lutris.runners import ADDON_RUNNERS, BUILTIN_RUNNERS, inject_runners, remove_addon_runners
from lutris.runners.json import JSON_RUNNER_USER_DIR, JsonRunner
from lutris.runners.model import ModelRunner
from lutris.runners.model_validator import validate, validate_runner_name
from lutris.runners.runner import Runner
from lutris.runners.yaml import YAML_RUNNER_USER_DIR, YamlRunner
from lutris.util import system
from lutris.util.portals import FileManagerPortal
from lutris.util.strings import gtk_safe
from lutris.util.yaml import write_yaml_to_file


class RunnerConfigCreator:
    def __init__(
        self,
        label: str = "",
        tooltip: str = "",
        widget_class: Type[BaseRunnerConfigBox] | None = None,
        icon_name: str = "",
        from_dict_override: Callable[[BaseRunnerConfigBox, dict[str, Any]], bool] | None = None,
        to_dict_override: Callable[[BaseRunnerConfigBox, dict[str, Any]], bool] | None = None,
    ) -> None:
        self.label: str = label
        self.tooltip: str = tooltip
        self.icon_name: str = icon_name
        self.widget_class: Type[BaseRunnerConfigBox] | None = widget_class

        from_dict_functor: Callable[[BaseRunnerConfigBox, dict[str, Any]], bool] | None = None
        if from_dict_override:
            from_dict_functor = from_dict_override
        elif self.widget_class:
            # extract the from_dict callable from the base widget class
            from_dict_functor = self.widget_class.from_dict

        to_dict_functor: Callable[[BaseRunnerConfigBox, dict[str, Any]], bool] | None = None
        if to_dict_override:
            to_dict_functor = to_dict_override
        elif self.widget_class:
            # extract the to_dict callable to the base widget class
            to_dict_functor = self.widget_class.to_dict

        def to_dict_wrapper(output_dict: dict[str, Any], input_config_box: BaseRunnerConfigBox) -> bool:
            if to_dict_functor:
                return to_dict_functor(input_config_box, output_dict)
            return True

        def from_dict_wrapper(output_config_box: BaseRunnerConfigBox, input_dict: dict[str, Any]) -> bool:
            if from_dict_functor:
                return from_dict_functor(output_config_box, input_dict)
            return True

        self.to_dict: Callable[[dict[str, Any], BaseRunnerConfigBox], bool] = to_dict_wrapper
        self.from_dict: Callable[[BaseRunnerConfigBox, dict[str, Any]], bool] = from_dict_wrapper


RUNNER_CONFIG_SCHEMA = {
    "general": RunnerConfigCreator(
        label=_("General Settings"),
        tooltip=_("General settings for the runner"),
        widget_class=RunnerGeneralBox,
        icon_name="emblem-system-symbolic",
    ),
    "game_options": RunnerConfigCreator(
        label=_("Game Options"),
        tooltip=_("Specify the game options for the config"),
        widget_class=GameOptionsBox,
        icon_name="emblem-system-symbolic",
    ),
    "runner_options": RunnerConfigCreator(
        label=_("Runner Options"),
        tooltip=_("Specify the runner options for the config"),
        widget_class=RunnerOptionsBox,
        icon_name="emblem-system-symbolic",
    ),
    "system_options_override": RunnerConfigCreator(
        label=_("System Options Override"),
        tooltip=_("Overrides for the System Options panel in the runner configuration"),
        widget_class=SystemOptionsOverrideBox,
        icon_name="emblem-system-symbolic",
    ),
}


class CreateRunnerBox(Gtk.Box):
    """Box for creating a runner"""

    COL_SIDEBAR_BUTTON = 0

    def __init__(self, **kwargs) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, **kwargs)
        self.set_margin_top(12)
        self.set_margin_bottom(12)

        sidebar = Gtk.ListBox()
        sidebar.connect("row-activated", self._on_sidebar_activated)

        self.stack = Gtk.Stack()
        self.stack.set_vhomogeneous(False)
        self.stack.set_interpolate_size(True)

        toplevel_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        toplevel_box.set_margin_start(12)
        toplevel_box.set_margin_end(12)
        toplevel_box.set_spacing(4)
        toplevel_box.append(sidebar)
        toplevel_box.append(self.stack)
        toplevel_box.set_size_request(1080, 720)

        self.config_boxes: dict[str, BaseRunnerConfigBox] = {}
        for runner_field, config_creator in RUNNER_CONFIG_SCHEMA.items():
            if not callable(config_creator.widget_class):
                continue

            stack_id = f"{runner_field}-stack"
            self.config_boxes[runner_field] = config_creator.widget_class(dict_key=runner_field)
            self.stack.add_named(self.config_boxes[runner_field], stack_id)
            sidebar.append(
                self._get_sidebar_button(
                    text=_(config_creator.label),
                    tooltip=config_creator.tooltip,
                    icon_name=config_creator.icon_name,
                )
            )

        self.append(toplevel_box)
        toplevel_box.set_hexpand(True)
        toplevel_box.set_vexpand(True)

    def to_dict(self) -> dict[str, Any]:
        """Populate the runner dict with the values from each runner config widget"""
        runner_dict: dict[Any, Any] = {}
        for runner_field, runner_schema in RUNNER_CONFIG_SCHEMA.items():
            runner_schema.to_dict(runner_dict, self.config_boxes[runner_field])

        return runner_dict

    def from_dict(self, runner_dict: dict[str, Any]) -> bool:
        """Update the widget values using the runner config dict"""
        loaded_no_errors = True
        for runner_field, runner_schema in RUNNER_CONFIG_SCHEMA.items():
            runner_box_widget = self.config_boxes.get(runner_field)
            if not runner_box_widget:
                continue
            if not runner_schema.from_dict(runner_box_widget, runner_dict):
                # Continue loading the other fields into the UI even if a previous field
                # has failed
                loaded_no_errors = False

        return loaded_no_errors

    def _on_sidebar_activated(self, _sidebar, row: Gtk.ListBoxRow) -> None:
        row_index = row.get_index()
        child = self.stack.get_first_child()
        idx = 0
        while child is not None:
            next_child = child.get_next_sibling()
            if idx == row_index:
                self.stack.set_visible_child(child)
                break
            child = next_child
            idx += 1

    def _get_sidebar_button(self, text: str, tooltip: str, icon_name: str) -> Gtk.Box:
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        hbox.set_margin_top(12)
        hbox.set_margin_bottom(12)
        hbox.set_tooltip_text(tooltip)

        icon = Gtk.Image.new_from_icon_name(icon_name)
        hbox.append(icon)
        icon.set_margin_start(2)

        label = Gtk.Label(label=text)
        label.set_yalign(0.5)
        hbox.append(label)
        return hbox


class RunnerConfigEditMode(Enum):
    CREATE = 0
    UPDATE = 1


class RunnerConfigFileFormats(str, Enum):
    JSON = "json"
    YAML = "yml"


class RunnerNameEntry(Gtk.Entry, Gtk.Editable):  # type:ignore[misc]
    def do_insert_text(self, new_text, length, position):
        """Filter inserted characters to only accept alphanumeric and dashes
        Do not allow backslashes or forward slashes to prevent upward path traverseral
        """
        new_text = "".join([c for c in new_text if c.isalnum() or c == "-"])
        length = len(new_text)
        self.get_buffer().insert_text(position, new_text, length)
        return position + length


class EditRunnerConfigDialog(SavableModelessDialog):
    """Allow creation of a runner config JSON"""

    __gsignals__ = {
        "runner-saved": (GObject.SIGNAL_RUN_FIRST, None, (str,)),
        "runner-deleted": (GObject.SIGNAL_RUN_FIRST, None, (str,)),
    }

    def __init__(
        self, parent: Gtk.Widget | None = None, edit_mode=RunnerConfigEditMode.CREATE, runner: Runner | None = None
    ):
        super().__init__(_("Create New Runner Config"), parent=parent)  # type:ignore[arg-type]

        label = Label(_("Runner File Prefix"))
        self._create_runner_box = CreateRunnerBox()

        self._runner_name_entry = RunnerNameEntry()
        self._runner_name_entry.set_tooltip_text(
            _("The prefix used to name the runner file for the runner in the form of <runner-file-prefix>.(json|yml)")
        )
        self._runner_name_entry.connect("changed", self._on_runner_name_changed)

        self._runner_config_path: Path | None = None

        runner_fileformat_box = self._get_runner_format_box()

        # Only allow editing the runner name when creating a new runner
        # Existing runners cannot have their runner name changed as the save location would change
        # Also prevent changing the file format type as well
        if edit_mode == RunnerConfigEditMode.UPDATE:
            if isinstance(runner, ModelRunner):
                self._runner_name_entry.set_sensitive(False)
                self.from_dict(runner.to_dict(), runner.name)
                self._runner_format_dropdown.set_active_id(
                    RunnerConfigFileFormats.JSON if isinstance(runner, JsonRunner) else RunnerConfigFileFormats.YAML
                )
                self._runner_format_dropdown.set_sensitive(False)
                self._runner_config_path = runner.file_path

            # Add a delete button before the save button in the Edit case
            self._delete_button = Gtk.Button(label=_("Delete"), width_request=80)
            self._delete_button.set_valign(Gtk.Align.CENTER)
            self._delete_button.add_css_class("destructive-action")
            self._delete_button.connect("clicked", self._on_delete_clicked)
            self._delete_button.set_sensitive(bool(self._runner_config_path and self._runner_config_path.exists()))
            header_bar = self.get_header_bar()
            header_bar.pack_end(self._delete_button)

        # Show the save button if the runner name entry is non-empty
        self.save_button.set_sensitive(bool(self._runner_name_entry.get_text()))

        name_box = Gtk.Box(spacing=4, margin_start=10, margin_end=10)
        name_box.append(label)
        name_box.append(self._runner_name_entry)
        self._runner_name_entry.set_hexpand(True)

        self.get_content_area().append(name_box)
        self.get_content_area().append(runner_fileformat_box)
        self.get_content_area().append(self._create_runner_box)
        self._create_runner_box.set_hexpand(True)

    def _get_runner_format_box(self):
        box = Gtk.Box(spacing=4, margin_start=10, margin_end=10)
        label = Label(_("Runner Format Type"))

        self._runner_format_dropdown = KeyValueDropDown()
        for fileformat in RunnerConfigFileFormats:
            self._runner_format_dropdown.append(item_id=fileformat.value, label=fileformat.name)
        self._runner_format_dropdown.set_tooltip_text(_("The file format to used when saving the runner"))
        self._runner_format_dropdown.connect("changed", self._on_runner_name_changed)
        self._runner_format_dropdown.set_active_id(RunnerConfigFileFormats.YAML)

        open_dir_button = Gtk.Button.new_from_icon_name("folder-symbolic")
        open_dir_button.set_tooltip_text(_("Open runner location in file browser"))

        open_dir_button.connect("clicked", self._open_in_file_browser, self)

        box.append(label)
        box.append(self._runner_format_dropdown)
        self._runner_format_dropdown.set_hexpand(True)
        box.append(open_dir_button)

        return box

    def _open_in_file_browser(self, _open_dir_button: Gtk.Button, _gparam):
        runner_config_path = self.runner_config_path
        if runner_config_path and runner_config_path.exists():
            FileManagerPortal().show_items([runner_config_path])

    def _on_runner_name_changed(self, _format_dropdown: KeyValueDropDown):
        self.save_button.set_sensitive(bool(self._runner_name_entry.get_text()))

    @property
    def runner_config_path(self):
        if self._runner_config_path and self._runner_config_path.exists():
            return self._runner_config_path

        runner_name = self._runner_name_entry.get_text()
        if not runner_name:
            return None

        runner_format = self._runner_format_dropdown.get_active_id()
        if runner_format == RunnerConfigFileFormats.YAML:
            self._runner_config_path = (YAML_RUNNER_USER_DIR / f"{runner_name}.{runner_format}").resolve()

        elif runner_format == RunnerConfigFileFormats.JSON:
            self._runner_config_path = (JSON_RUNNER_USER_DIR / f"{runner_name}.{runner_format}").resolve()

        return self._runner_config_path

    def _inject_runner(self, runner_config_path: Path):
        runner_name = self._runner_name_entry.get_text()

        runner_format = self._runner_format_dropdown.get_active_id()
        if runner_format == RunnerConfigFileFormats.JSON:
            new_runner = type(runner_name, (JsonRunner,), {"json_path": runner_config_path})
        else:
            new_runner = type(runner_name, (YamlRunner,), {"yaml_path": runner_config_path})

        # Clear the any cached specs for this runner to refresh its options
        if issubclass(new_runner, ModelRunner):
            new_runner._cached_runner_specs.pop(str(runner_config_path), None)
        inject_runners(runners={runner_name: new_runner})
        return new_runner

    def to_dict(self) -> dict[str, Any]:
        """Populate the runner dict with the values from the runner config dialog"""
        # Set the "name" key to the name in the runner name entry box
        runner_dict = {"name": self._runner_name_entry.get_text()}
        runner_dict.update(self._create_runner_box.to_dict())
        return runner_dict

    def from_dict(self, runner_dict: dict[str, Any], runner_name_fallback: str) -> bool:
        """Update the dialog values using the runner config dict
        The runner_name_fallback string is used if the runner dictionary does not
        contain a name key
        """
        runner_name: str = runner_dict.get("name", runner_name_fallback)
        self._runner_name_entry.set_text(runner_name)
        return self._create_runner_box.from_dict(runner_dict)

    def save_to_disk(
        self, runner_format: RunnerConfigFileFormats, runner_config_path: Path, runner_dict: dict[str, Any]
    ) -> None:
        runner_config_path.parent.mkdir(parents=True, exist_ok=True)
        if runner_format == RunnerConfigFileFormats.JSON:
            # Make json directory runner directory if it doesn't exist
            with runner_config_path.open("w", encoding="utf-8") as runner_file:
                json.dump(runner_dict, runner_file, indent=4)
                runner_file.write("\n")
        elif runner_format == RunnerConfigFileFormats.YAML:
            write_yaml_to_file(config=runner_dict, filepath=str(runner_config_path))

    def on_save(self, _save_button: Gtk.Button):
        runner_dict: dict[str, Any] = self.to_dict()
        runner_name = self._runner_name_entry.get_text()
        runner_format = self._runner_format_dropdown.get_active_id()
        runner_config_path = self.runner_config_path

        msg_str = _("Cannot save new runner '%s'\nA builtin runner with the same name exists and cannot be overriden")
        if runner_name in BUILTIN_RUNNERS:
            ErrorDialog(
                error=msg_str % (runner_name),
                parent=self,
            )
            return

        if not runner_config_path:
            ErrorDialog(
                error=_("Cannot save new runner '%s''\nThere is no configured runner path") % (runner_name),
                parent=self,
            )
            return

        validate_result = validate(runner_dict)
        if validate_result.get_errors():
            error_string = "\n".join([f"{error.key_path}: {error.message}" for error in validate_result.get_errors()])
            ErrorDialog(
                error=_("Cannot save new runner '%s'\n%s") % (runner_name, gtk_safe(error_string)),
                parent=self,
            )
            return

        runner_name_validate_result = validate_runner_name(runner_name)
        if runner_name_validate_result.get_errors():
            error_string = "\n".join(
                [f"{error.key_path}: {error.message}" for error in runner_name_validate_result.get_errors()]
            )
            ErrorDialog(
                error=_("Cannot save new runner '%s'\n%s") % (runner_name, gtk_safe(error_string)),
                parent=self,
            )
            return

        if runner_format == RunnerConfigFileFormats.JSON:
            if not runner_config_path.is_relative_to(JSON_RUNNER_USER_DIR):
                ErrorDialog(
                    error=_(
                        "Cannot save new runner '%s' to path '%s'\n"
                        "Runner name cannot contain '.' and the path must be relative to '%s'"
                    )
                    % (runner_name, runner_config_path, JSON_RUNNER_USER_DIR),
                    parent=self,
                )
                return

        elif runner_format == RunnerConfigFileFormats.YAML:
            if not runner_config_path.is_relative_to(YAML_RUNNER_USER_DIR):
                ErrorDialog(
                    error=_(
                        "Cannot save new runner '%s' to path '%s'\n"
                        "Runner name cannot contain '.' and the path must be relative to '%s'"
                        % (runner_name, runner_config_path, YAML_RUNNER_USER_DIR)
                    ),
                    parent=self,
                )
                return

        self.save_to_disk(RunnerConfigFileFormats(runner_format), runner_config_path, runner_dict)
        # Injects the runner into the list of addon runners
        if self._inject_runner(runner_config_path):
            self.emit("runner-saved", runner_name)

        self.destroy()

    def _on_delete_clicked(self, _delete_button: Gtk.Button):
        runner_name = self._runner_name_entry.get_text()
        runner_config_path = self.runner_config_path
        if not runner_config_path or not runner_config_path.exists() or runner_name not in ADDON_RUNNERS:
            return
        dialog = QuestionDialog(
            {
                "parent": self.get_root(),
                "title": _('Do you want to delete the runner definition for "%s"?') % runner_name,
                "question": _("This will uninstall the runner and remove its defintion <b>%s</b> from the filesystem.")
                % str(runner_config_path),
            }
        )
        if Gtk.ResponseType.YES == dialog.result:
            runner_types = remove_addon_runners([runner_name])
            for runner_type in runner_types:
                # uninstall the if it is installed
                runner = runner_type()
                if runner.is_installed():
                    runner.uninstall()

                system.remove_folder(str(runner_config_path))
                self.emit("runner-deleted", runner.name)
                self.destroy()
