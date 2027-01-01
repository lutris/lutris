# Standard Library
import os
from enum import Enum
from gettext import gettext as _

# Lutris Modules
from lutris.exceptions import MissingGameExecutableError
from lutris.runners.runner import Runner
from lutris.util import display, system
from lutris.util.strings import split_arguments

CORE_LIBRARY = "libmupen64plus.so.2"
# Choice that leaves a setting as it is in the configuration of Mupen64Plus
MUPEN64PLUS_SETTING = ""


class VideoPlugin(Enum):
    """The video plugins that come with Mupen64Plus, by the name it knows them by"""

    RICE = "mupen64plus-video-rice"
    GLIDE64MK2 = "mupen64plus-video-glide64mk2"


def get_resolution_choices() -> list[tuple[str, str]]:
    resolutions = display.get_display_manager().get_resolutions()
    return [(_("As set in Mupen64Plus"), MUPEN64PLUS_SETTING)] + list(zip(resolutions, resolutions))


class mupen64plus(Runner):
    human_name = _("Mupen64Plus")
    description = _("Nintendo 64 emulator")
    platform_dict = Runner.to_platform_dict([_("Nintendo 64")])
    runner_executable = "mupen64plus/mupen64plus"
    game_options = [
        {
            "option": "main_file",
            "required": True,
            "type": "file",
            "label": _("ROM file"),
            "help": _("The game data, commonly called a ROM image."),
        },
        {
            "option": "args",
            "type": "string",
            "label": _("Arguments"),
            "help": _("Command line arguments used when launching the game"),
        },
    ]
    runner_options = [
        {
            "option": "fullscreen",
            "type": "bool",
            "label": _("Fullscreen"),
            "default": True,
        },
        {"option": "hideosd", "type": "bool", "label": _("Hide OSD"), "default": True},
        {
            "option": "resolution",
            "type": "choice",
            "choices": get_resolution_choices,
            "default": MUPEN64PLUS_SETTING,
            "label": _("Resolution"),
        },
        {
            "option": "video_plugin",
            "type": "choice",
            "choices": [
                (_("As set in Mupen64Plus"), MUPEN64PLUS_SETTING),
                (_("Rice"), VideoPlugin.RICE.value),
                (_("Glide64mk2"), VideoPlugin.GLIDE64MK2.value),
            ],
            "default": MUPEN64PLUS_SETTING,
            "label": _("Video plugin"),
            "help": _("The plugin that renders the graphics. Games can look better with one or the other."),
        },
    ]

    def get_command(self) -> list[str]:
        return super().get_command() + self.get_build_arguments()

    def get_build_arguments(self) -> list[str]:
        """Point Mupen64Plus to its core library, its plugins and its data files, which it
        would otherwise look for in the working directory. It keeps the user's files in
        ~/.config/mupen64plus and ~/.local/share/mupen64plus on its own."""
        build_dir = self.get_build_dir()
        if not build_dir:
            # Another Mupen64Plus (e.g. the one of the system) finds its own files.
            return []
        # Mupen64Plus saves these paths in its config file. --nosaveoptions would prevent it,
        # but then Mupen64Plus 2.6 never creates the config file for the user to edit.
        return [
            "--corelib",
            os.path.join(build_dir, CORE_LIBRARY),
            "--plugindir",
            build_dir,
            "--datadir",
            build_dir,
        ]

    def play(self):
        arguments = self.get_command()
        if self.runner_config.get("hideosd"):
            arguments.append("--noosd")
        else:
            arguments.append("--osd")
        if self.runner_config.get("fullscreen"):
            arguments.append("--fullscreen")
        else:
            arguments.append("--windowed")
        resolution = self.runner_config.get("resolution")
        if resolution:
            arguments += ["--resolution", resolution]
        video_plugin = self.runner_config.get("video_plugin")
        if video_plugin:
            arguments += ["--gfx", video_plugin]
        arguments += split_arguments(self.game_config.get("args") or "")
        rom = self.game_config.get("main_file") or ""
        if not system.path_exists(rom):
            raise MissingGameExecutableError(filename=rom)
        arguments.append(rom)
        return {"command": arguments}
