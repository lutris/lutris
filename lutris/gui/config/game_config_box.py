"""Contains the Game Option tab widgets for a game
Every Game Option box contains a primary config and 0 or more
launch configs that can be edited
"""

import shlex
from gettext import gettext as _
from pathlib import Path
from typing import Any

# Third Party Libraries
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

# Lutris Modules
from lutris.config import LutrisConfig
from lutris.game import Game
from lutris.gui.config.boxes import ConfigBox, ConfigWidgetGenerator
from lutris.gui.widgets.common import Label
from lutris.util.log import logger


def _check_executable_exists(_option_key: str, *_args, **kwargs) -> str | None:
    """
    The launch configs executable paths are resolved based on the configured runner for the game
    Wine has its own logic for determining the executable path
    (It checks the path case-insensitively and looks in the game_path before the working dir)
    An empty executable path is OK for validation as the "exe" option is optional as it
    is appended to the "command" option after word splitting
    """

    runner = kwargs.get("runner")
    if not runner:
        # If the runner is not available, the executable path can't be validated
        return None

    launch_config = kwargs.get("active_config", {})
    exe = launch_config.get("exe") or ""
    if not exe:
        return None
    exe_path = Path(runner.resolve_config_path(exe, runner.get_launch_config_exe_dir(launch_config)))
    if not exe_path.is_file():
        return _("<b>Warning</b> Executable file '%s' does not exist") % (str(exe_path.resolve()),)

    return None


LAUNCH_CONFIG_GAME_OPTIONS: list[dict[str, Any]] = [
    {
        "option": "name",
        "type": "string",
        "label": _("Name"),
        "default": _("New Launch Config"),
        "help": _("The name of the Launch Config"),
    },
    {
        "option": "command",
        "type": "command_line",
        "label": _("Command"),
        "help": _(
            "The command to run. The command is split on spaces. Double quotes can be used to prevent word splitting"
        ),
    },
    {
        "option": "exe",
        "type": "file",
        "label": _("Executable"),
        "help": _(
            "Executable file that is passed as the first argument to the runner executable or `command` option if set"
        ),
        "warning": _check_executable_exists,
    },
    {
        "option": "args",
        "type": "string",
        "label": _("Arguments"),
        "help": _("The arguments for the launch config"),
        "validator": shlex.split,
    },
    {
        "option": "working_dir",
        "type": "directory",
        "label": _("Working directory"),
        "help": _(
            "The directory where the executable is run from.\nBy default, Lutris uses the directory of the executable."
        ),
    },
]

NEW_LAUNCH_CONFIG_NAME = _("New Launch Config")


def append_launch_config_to_primary_config(game_config: dict[Any, Any]) -> dict[str, Any]:
    """
    Generates a launch config with a new name
    and append it to the primary config "launch_configs" list

    Return a reference to the new config
    """
    new_launch_config = {"name": NEW_LAUNCH_CONFIG_NAME}

    game_config.setdefault("launch_configs", []).append(new_launch_config)
    return new_launch_config


class GameBox(ConfigBox):
    config_section = "game"

    def __init__(self, config_level: str, lutris_config: LutrisConfig, game: Game, **kwargs):
        ConfigBox.__init__(
            self,
            config_level,
            lutris_config,
            game,
            widget_container=Gtk.Box(orientation=Gtk.Orientation.VERTICAL),
            **kwargs,
        )
        # Store off a separate widget generator for launch configs
        self._launch_config_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self._launch_config_widget_generator: ConfigWidgetGenerator | None = None
        # Set while we rename an entry in the dropdown, so the selection changes that causes are ignored
        self._renaming_launch_config = False

        self.runner = game.runner
        if not self.runner:
            logger.warning("No runner in game supplied to GameBox")
            return

        self.options = self.runner.game_options

        self._launch_config_dropdown_index = 0
        self._launch_config_box: Gtk.Box = self._get_launch_config_box()

        action_id = "remove"
        remove_action = Gio.SimpleAction.new(name=action_id)
        remove_action.connect("activate", self._on_delete_action)
        option_action_group = Gio.SimpleActionGroup()
        option_action_group.insert(remove_action)
        self.insert_action_group("option", option_action_group)

        self._popup_menu_model = Gio.Menu()
        self._popup_menu_model.append(_("Remove Launch Config"), f"option.{action_id}")

        # ConfigBox has already added the primary config's widgets and the 'no options' label;
        # the launch config widgets go above them.
        self.prepend(self._launch_config_container)
        self.prepend(self._launch_config_box)

    @property
    def launch_config_dropdown_index(self) -> int:
        return self._launch_config_dropdown_index

    @launch_config_dropdown_index.setter
    def launch_config_dropdown_index(self, value: int) -> None:
        self._launch_config_dropdown_index = value
        # Enable/disable the delete options based on the selected index
        self._delete_button.set_visible(self._launch_config_dropdown_index != 0)

    # "launch_config" methods
    def _get_launch_config_box(self) -> Gtk.Box:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            margin_start=18,
            margin_end=18,
            margin_top=18,
            margin_bottom=18,
        )
        label = Label(_("Launch Config"))

        self._add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self._add_button.set_tooltip_text(_("Add new launch config"))
        self._add_button.connect("clicked", self._on_add)

        self._delete_button = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
        self._delete_button.set_tooltip_text(_("Remove selected launch config"))
        # Only visible when the launch config is not set to the primary value
        self._delete_button.set_visible(False)
        self._delete_button.connect("clicked", self._on_delete_button)

        self._launch_config_names = self._get_launch_config_names()
        self._launch_config_dropdown = Gtk.DropDown(model=self._launch_config_names, hexpand=True)
        self._launch_config_dropdown.set_factory(self._get_launch_config_name_factory())
        self._launch_config_dropdown.set_tooltip_text(
            _("Launch config name editable via the 'Name' entry below.\n%s launch config name cannot be changed")
            % Game.PRIMARY_LAUNCH_CONFIG_NAME
        )
        self._launch_config_dropdown.set_selected(0)
        self._launch_config_dropdown.connect("notify::selected", self._on_launch_config_dropdown_changed)

        click_gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click_gesture.connect("pressed", self._launch_config_dropdown_popup_menu)
        self._launch_config_dropdown.add_controller(click_gesture)

        box.append(label)
        box.append(self._launch_config_dropdown)
        box.append(self._add_button)
        box.append(self._delete_button)

        return box

    @staticmethod
    def _get_launch_config_name_factory() -> Gtk.ListItemFactory:
        """Shows the launch config names ellipsized in the middle, as they can be long."""

        def on_setup(_factory, list_item):
            list_item.set_child(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE))

        def on_bind(_factory, list_item):
            list_item.get_child().set_text(list_item.get_item().get_string())

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        return factory

    def _on_launch_config_dropdown_changed(self, _widget: Gtk.DropDown, _pspec) -> None:
        """Action called when the active dropdown selection is changed."""
        if self._renaming_launch_config:
            return

        self._refresh_active_launch_config()

    def _refresh_active_launch_config(self) -> None:
        active_entry_changed = self._update_active_launch_config()
        if active_entry_changed:
            # Update the widget values with the launch config if the dropdown selection changes
            self.update_launch_config_widget_values()
        self.update_widgets()

    def _select_launch_config(self, index: int) -> None:
        """Selects the dropdown entry at 'index', and shows it even if it was already selected;
        after a removal, the same index can hold a different launch config."""
        if self._launch_config_dropdown.get_selected() == index:
            self._refresh_active_launch_config()
        else:
            self._launch_config_dropdown.set_selected(index)

    def _get_launch_config_names(self) -> Gtk.StringList:
        """Populated with the default game config"""
        names = Gtk.StringList()
        names.append(str(Game.PRIMARY_LAUNCH_CONFIG_NAME))

        if self.lutris_config.raw_game_config:
            game_config = self.lutris_config.raw_game_config
            launch_configs = game_config.get("launch_configs", [])
            for launch_config in launch_configs:
                config_name = launch_config.get("name")
                if not config_name:
                    config_name = NEW_LAUNCH_CONFIG_NAME
                names.append(config_name)
        return names

    def _add_launch_config(self) -> None:
        """Adds a new entry for the launch config to the dropdown"""
        if not self.lutris_config:
            return

        # Append a new launch config to the primary config
        launch_config = append_launch_config_to_primary_config(self.lutris_config.raw_game_config)
        self._launch_config_names.append(launch_config["name"])

        # Change the dropdown to show the newly added launch config
        self._select_launch_config(self._launch_config_names.get_n_items() - 1)

    def _on_add(self, _widget) -> None:
        self._add_launch_config()

    def _delete_selected_launch_config(self) -> None:
        old_dropdown_index = self.launch_config_dropdown_index

        # Index 0 refers to the primary config, which can't be deleted
        if old_dropdown_index <= 0:
            return

        # Delete the launch config from the game config object
        launch_config_index = old_dropdown_index - 1
        if self.lutris_config:
            raw_game_config = self.lutris_config.raw_game_config
            raw_launch_configs = raw_game_config.get("launch_configs", [])
            if launch_config_index < len(raw_launch_configs):
                del raw_launch_configs[launch_config_index]

        # Removing the selected entry makes the dropdown pick another one itself;
        # we ignore that and choose: the next entry, or the primary one if there isn't one.
        self._renaming_launch_config = True
        try:
            self._launch_config_names.remove(old_dropdown_index)
        finally:
            self._renaming_launch_config = False

        if old_dropdown_index < self._launch_config_names.get_n_items():
            self._select_launch_config(old_dropdown_index)
        else:
            self._select_launch_config(0)

    def _launch_config_dropdown_popup_menu(self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float) -> None:
        """Create popup menu that can remove the launch config"""
        # The primary entry isn't a launch config so it cannot be deleted
        if self.launch_config_dropdown_index == 0:
            return

        popover = Gtk.PopoverMenu.new_from_model(self._popup_menu_model)
        popover.set_has_arrow(False)
        popover.set_parent(self._launch_config_dropdown)
        popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
        click_rect = Gdk.Rectangle()
        click_rect.x = int(x)
        click_rect.y = int(y)
        click_rect.width = 1
        click_rect.height = 1
        popover.set_pointing_to(click_rect)
        popover.popup()

    def _on_delete_button(self, _widget) -> None:
        self._delete_selected_launch_config()

    def _on_delete_action(self, action, parameter) -> None:
        self._delete_selected_launch_config()

    def _update_active_launch_config(self) -> bool:
        """Update the launch config entries being shown in the Config Generator
        Return true when the selected item changes
        """
        # Update the launch config index member
        selected = self._launch_config_dropdown.get_selected()
        if selected == Gtk.INVALID_LIST_POSITION:
            return False

        self.launch_config_dropdown_index = selected
        if self.launch_config_dropdown_index == 0:
            self.set_primary_config_container_visibility(True)
            self.set_launch_config_container_visibility(False)
            self.set_active_launch_config(-1)
        else:
            self.set_primary_config_container_visibility(False)
            self.set_launch_config_container_visibility(True)
            self.set_active_launch_config(self._launch_config_dropdown_index - 1)

        return True

    @property
    def advanced_visibility(self):
        return self._advanced_visibility

    @advanced_visibility.setter
    def advanced_visibility(self, value):
        """When the advanced setting is turned off, set the box that contains
        the Launch Config drop down widgets to hidden.
        Afterwards show the primary launch config

        When the setting is turned back on, the containing box visibility
        will be reset to true
        """

        if value:
            self._launch_config_box.set_visible(True)
        else:
            # Select the Primary Launch Config to show it again,
            # then hide the launch config dropdown
            self._select_launch_config(0)
            self._launch_config_box.set_visible(False)

        # Call the normal base class advanced functionality
        self._advanced_visibility = value
        self.update_widgets()

    def generate_widgets(self) -> None:
        """Generate the Launch Config widgets, with the normal widgets"""
        super().generate_widgets()
        self.generate_launch_config_widgets()

    def generate_launch_config_widgets(self) -> None:
        """Adds widgets for the launch config."""

        launch_config_gen = self.get_launch_config_widget_generator()
        for option in LAUNCH_CONFIG_GAME_OPTIONS:
            try:
                launch_config_gen.add_container(option)
            except Exception as ex:
                logger.exception("Failed to generate option widget for '%s': %s", option.get("option"), ex)

        self.update_widgets()

    def get_launch_config_widget_generator(self) -> ConfigWidgetGenerator:
        """Returns a generator for creating widgets for the launch config"""
        if self._launch_config_widget_generator:
            return self._launch_config_widget_generator

        self._launch_config_widget_generator = ConfigWidgetGenerator(self, self._launch_config_container)
        self._launch_config_widget_generator.changed.register(self._on_launch_config_option_changed)
        # Initially the primary config widgets are showing, so hide the launch config widget container
        self.set_launch_config_container_visibility(False)

        return self._launch_config_widget_generator

    def update_widgets(self):
        """Update both the primary game config and launch config widgets"""
        super().update_widgets()
        if self._launch_config_widget_generator:
            self._launch_config_widget_generator.update_widgets()

    def update_launch_config_widget_values(self) -> None:
        if self._launch_config_widget_generator:
            # Rebuild the option widgets
            for option_key, container in self._launch_config_widget_generator.option_containers.items():
                option_def = container.lutris_option  # type:ignore[attr-defined]
                wrapper = self._launch_config_widget_generator.wrappers[option_key]
                self._launch_config_widget_generator.generate_widget(option_def, wrapper)
            # Fix the reset button visibility for each option widget
            for option_key, reset_button in self._launch_config_widget_generator.reset_buttons.items():
                show_button = option_key in self._launch_config_widget_generator.raw_config_view
                reset_button.set_visible(show_button)

    def set_primary_config_container_visibility(self, visible: bool) -> None:
        if self._widget_container:
            self._widget_container.set_visible(visible)

    def set_launch_config_container_visibility(self, visible: bool) -> None:
        if self._launch_config_container:
            self._launch_config_container.set_visible(visible)

    def set_active_launch_config(self, index: int) -> None:
        """Update the launch config widget generator to show the launch config values
        at the specified index in the "launch_configs" array
        """
        if self._launch_config_widget_generator:
            # delete the "active_config" key from the callback kwargs
            # if a negative index is passed in
            if index < 0:
                self._launch_config_widget_generator.callback_kwargs.pop("active_config", None)
                self._launch_config_widget_generator.callback_kwargs.pop("runner", None)
                return

            raw_launch_configs = self._launch_config_widget_generator.raw_config.get("launch_configs", [])
            if index < len(raw_launch_configs):
                self._launch_config_widget_generator.raw_config_view = raw_launch_configs[index]
                self._launch_config_widget_generator.config_view = raw_launch_configs[index]
                # Used to pass in the active launch configs and the runner instance used for this game
                # to any callbacks that the widget generator performs
                self._launch_config_widget_generator.callback_kwargs["runner"] = self.runner
                self._launch_config_widget_generator.callback_kwargs["active_config"] = raw_launch_configs[index]
                # Set the default directory file chooser directory to the resolved launch config dir
                self._launch_config_widget_generator.default_directory = self.runner.get_launch_config_exe_dir(
                    raw_launch_configs[index]
                )

    def _on_launch_config_option_changed(self, option_key, new_value) -> None:
        """Updates the launch config list with the name"""
        if option_key != "name":
            return

        index = self._launch_config_dropdown_index
        if index > 0:
            # Replacing the selected entry makes the dropdown pick another one itself, and switching
            # to it would rebuild the very widgets being edited; so we ignore that and select it again.
            self._renaming_launch_config = True
            try:
                self._launch_config_names.splice(index, 1, [new_value])
                self._launch_config_dropdown.set_selected(index)
            finally:
                self._renaming_launch_config = False
