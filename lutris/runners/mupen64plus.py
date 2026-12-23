# Standard Library
import os
from gettext import gettext as _

# Lutris Modules
from lutris.exceptions import MissingGameExecutableError
from lutris.runners.runner import Runner
from lutris.util import system

CORE_LIBRARY = "libmupen64plus.so.2"


class mupen64plus(Runner):
    human_name = _("Mupen64Plus")
    description = _("Nintendo 64 emulator")
    platform_dict = Runner.to_platform_dict([_("Nintendo 64")])
    runner_executable = "mupen64plus/mupen64plus"
    game_options = [
        {
            "option": "main_file",
            "type": "file",
            "label": _("ROM file"),
            "help": _("The game data, commonly called a ROM image."),
        }
    ]
    runner_options = [
        {
            "option": "fullscreen",
            "type": "bool",
            "label": _("Fullscreen"),
            "default": True,
        },
        {"option": "hideosd", "type": "bool", "label": _("Hide OSD"), "default": True},
    ]

    def get_build_arguments(self) -> list[str]:
        """Point Mupen64Plus to its core library, its plugins and its data files, which it
        would otherwise look for in the working directory. It keeps the user's files in
        ~/.config/mupen64plus and ~/.local/share/mupen64plus on its own."""
        build_dir = self.get_build_dir()
        if not build_dir:
            # Another Mupen64Plus (e.g. the one of the system) finds its own files.
            return []
        return [
            # The paths of a build are not for the config file, which outlives it
            "--nosaveoptions",
            "--corelib",
            os.path.join(build_dir, CORE_LIBRARY),
            "--plugindir",
            build_dir,
            "--datadir",
            build_dir,
        ]

    def play(self):
        arguments = self.get_command() + self.get_build_arguments()
        if self.runner_config.get("hideosd"):
            arguments.append("--noosd")
        else:
            arguments.append("--osd")
        if self.runner_config.get("fullscreen"):
            arguments.append("--fullscreen")
        else:
            arguments.append("--windowed")
        rom = self.game_config.get("main_file") or ""
        if not system.path_exists(rom):
            raise MissingGameExecutableError(filename=rom)
        arguments.append(rom)
        return {"command": arguments}
