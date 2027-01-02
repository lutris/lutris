from gettext import gettext as _

from lutris.exceptions import MissingGameExecutableError
from lutris.runners.runner import Runner
from lutris.util import system


class xemu(Runner):
    human_name = _("xemu")
    platform_dict = Runner.to_platform_dict([_("Xbox")])
    description = _("Xbox emulator")
    runnable_alone = True
    runner_executable = "xemu/xemu"
    flatpak_id = "app.xemu.xemu"
    game_options = [
        {
            "option": "main_file",
            "required": True,
            "type": "file",
            "label": _("ISO file"),
            "help": _("DVD image in iso format"),
        }
    ]
    runner_options = [
        {
            "option": "fullscreen",
            "label": _("Fullscreen"),
            "type": "bool",
            "default": True,
        },
    ]

    # xemu currently uses an AppImage, no need for the runtime.
    system_options_override = [{"option": "disable_runtime", "default": True}]

    def play(self):
        """Run the game."""
        arguments = self.get_command()

        fullscreen = self.runner_config.get("fullscreen")
        if fullscreen:
            arguments.append("-full-screen")

        iso = self.game_config.get("main_file") or ""
        if not system.path_exists(iso):
            raise MissingGameExecutableError(filename=iso)
        arguments += ["-dvd_path", iso]
        return {"command": arguments}
