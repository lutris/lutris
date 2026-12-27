"""Migrate Redream games to the Flycast libretro core; the Redream runner was removed."""

import os

from lutris import settings
from lutris.database.games import get_games_by_runner, update_existing
from lutris.util.log import logger
from lutris.util.yaml import read_yaml_from_file, write_yaml_to_file

REDREAM_RUNNER = "redream"
LIBRETRO_RUNNER = "libretro"
FLYCAST_CORE = "flycast"


def migrate():
    """Run migration"""
    for pga_game in get_games_by_runner(REDREAM_RUNNER):
        logger.info("Migrating %s from Redream to the Flycast libretro core", pga_game["name"])
        if pga_game["configpath"]:
            config_path = os.path.join(settings.GAME_CONFIG_DIR, pga_game["configpath"] + ".yml")
            config = read_yaml_from_file(config_path)
            # Redream's options have no equivalent in the libretro runner
            config.pop(REDREAM_RUNNER, None)
            config.setdefault("game", {})["core"] = FLYCAST_CORE
            write_yaml_to_file(config, filepath=config_path)
        update_existing(id=pga_game["id"], runner=LIBRETRO_RUNNER)
