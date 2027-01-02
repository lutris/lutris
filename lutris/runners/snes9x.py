# Standard Library
import os
import xml.etree.ElementTree as etree
from gettext import gettext as _

# Lutris Modules
from lutris import settings
from lutris.exceptions import MissingGameExecutableError
from lutris.runners.runner import Runner
from lutris.util import system
from lutris.util.log import logger
from lutris.util.steam_runtime import Runtime

SNES9X_DIR = os.path.join(settings.DATA_DIR, "runners/snes9x")


class snes9x(Runner):
    description = _("Super Nintendo emulator")
    human_name = _("Snes9x")
    platform_dict = Runner.to_platform_dict([_("Nintendo SNES")])
    runnable_alone = True
    runner_executable = "snes9x/bin/snes9x-gtk"
    # The interface uses GTK 3, which the Steam Linux Runtime 4 doesn't have
    versioned_build_runtime = Runtime.STEAMRT3
    flatpak_id = "com.snes9x.Snes9x"
    game_options = [
        {
            "option": "main_file",
            "required": True,
            "type": "file",
            "label": _("ROM file"),
            "help": _("The game data, commonly called a ROM image."),
        }
    ]

    runner_options = [
        {"option": "fullscreen", "type": "bool", "section": _("Graphics"), "label": _("Fullscreen"), "default": "1"},
        {
            "option": "maintain_aspect_ratio",
            "type": "bool",
            "section": _("Graphics"),
            "label": _("Maintain aspect ratio (4:3)"),
            "default": "1",
            "help": _(
                "Super Nintendo games were made for 4:3 "
                "screens with rectangular pixels, but modern screens "
                "have square pixels, which results in a vertically "
                "squeezed image. This option corrects this by displaying "
                "rectangular pixels."
            ),
        },
        {
            "option": "sound_driver",
            "type": "choice",
            "label": _("Sound driver"),
            "advanced": True,
            "choices": (("SDL", "1"), ("ALSA", "2"), ("OSS", "0")),
            "default": "1",
        },
    ]

    @staticmethod
    def _remove_incomplete_config(config_file):
        """If Snes9x was killed by the timeout while it wrote its new config file, no game would
        start with what is left. Without the file, Snes9x creates it again."""
        try:
            etree.parse(config_file)
        except FileNotFoundError:
            pass
        except etree.ParseError as ex:
            logger.error("Snes9x created an invalid config file: %s", ex)
            os.remove(config_file)

    def set_option(self, option, value):
        config_file = os.path.expanduser("~/.snes9x/snes9x.xml")
        if not system.path_exists(config_file):
            # We don't need the help text; this is only to have Snes9x create its config file
            system.execute(self.get_command() + ["-help"], timeout=10)
            self._remove_incomplete_config(config_file)
        if not system.path_exists(config_file):
            logger.error("Snes9x config file creation failed")
            return
        tree = etree.parse(config_file)
        node = tree.find("./preferences/option[@name='%s']" % option)
        if node is not None:  # some settings are just for Lutris, they won't be in the file
            if isinstance(value, bool):
                value = "1" if value else "0"
            node.attrib["value"] = value
            tree.write(config_file)

    def play(self):
        for option_name in self.config.runner_config:
            self.set_option(option_name, self.runner_config.get(option_name))

        rom = self.game_config.get("main_file") or ""
        if not system.path_exists(rom):
            raise MissingGameExecutableError(filename=rom)
        return {"command": self.get_command() + [rom]}
