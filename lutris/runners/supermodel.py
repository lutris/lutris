"""Runner for Supermodel, built on its JSON definition"""

import os
import shutil
from typing import Any

from lutris.runners.json import JsonRunner, get_json_runner_path
from lutris.util import system
from lutris.util.log import logger

RUNNER_NAME = "supermodel"

# Folders of Supermodel. When there's a Config folder in its working directory, Supermodel
# keeps everything in the working directory; otherwise it uses its folders in the user's home,
# see Src/OSD/Unix/FileSystemPath.cpp in its source.
CONFIG_FOLDER = "Config"
ASSETS_FOLDER = "Assets"
# Folders of the files Supermodel writes, next to the Assets folder
USER_DATA_FOLDERS = ("NVRAM", "Saves")
CONFIG_FILE = "Supermodel.ini"
GAMES_FILE = "Games.xml"
MUSIC_FILE = "Music.xml"
GAMES_FILE_OPTION = "-game-xml-file="

LEGACY_HOME_DIR = "~/.supermodel"
CONFIG_HOME_DIR = "~/.config"
DATA_HOME_DIR = "~/.local/share"
CONFIG_HOME_VARIABLE = "XDG_CONFIG_HOME"
DATA_HOME_VARIABLE = "XDG_DATA_HOME"


def _get_home_dir(default_home: str, variable: str) -> str:
    """Return the folder Supermodel uses in the user's home: ~/.supermodel if there's one,
    or else its folder in 'default_home', or in the folder of an XDG variable if it isn't there."""
    legacy_dir = os.path.expanduser(LEGACY_HOME_DIR)
    if os.path.isdir(legacy_dir):
        return legacy_dir
    home_dir = os.path.join(os.path.expanduser(default_home), RUNNER_NAME)
    if not os.path.isdir(home_dir) and os.environ.get(variable):
        return os.path.join(os.environ[variable], RUNNER_NAME)
    return home_dir


def get_config_dir() -> str:
    """Return the folder Supermodel keeps its Config folder in"""
    return _get_home_dir(CONFIG_HOME_DIR, CONFIG_HOME_VARIABLE)


def get_data_dir() -> str:
    """Return the folder Supermodel keeps its saves, its NVRAM files and its assets in"""
    return _get_home_dir(DATA_HOME_DIR, DATA_HOME_VARIABLE)


class supermodel(JsonRunner):  # pylint: disable=invalid-name
    """Supermodel keeps the user's files in its folders of the user's home; nothing of the
    user's may be kept in the runner directory, which is deleted on updates and uninstalls."""

    def __init__(self, config=None):
        self.json_path = get_json_runner_path(RUNNER_NAME)
        super().__init__(config=config)

    def get_legacy_user_files(self) -> dict[str, str]:
        user_files = {
            os.path.join(CONFIG_FOLDER, CONFIG_FILE): os.path.join(get_config_dir(), CONFIG_FOLDER, CONFIG_FILE)
        }
        for folder in USER_DATA_FOLDERS:
            user_files[folder] = os.path.join(get_data_dir(), folder)
        return user_files

    def get_build_files(self) -> dict[str, str]:
        """Return the files of the build Supermodel only looks for in its folders of the
        user's home, mapped to where it looks for them."""
        build_dir = self.get_build_dir()
        if not build_dir:
            return {}
        return {
            os.path.join(build_dir, CONFIG_FOLDER, MUSIC_FILE): os.path.join(
                get_config_dir(), CONFIG_FOLDER, MUSIC_FILE
            ),
            os.path.join(build_dir, ASSETS_FOLDER): os.path.join(get_data_dir(), ASSETS_FOLDER),
        }

    def prelaunch(self) -> None:
        super().prelaunch()
        self.migrate_legacy_user_files()
        os.makedirs(get_data_dir(), exist_ok=True)
        for source, destination in self.get_build_files().items():
            if not os.path.exists(source):
                continue
            try:
                if os.path.isdir(source):
                    for name in os.listdir(source):
                        self._copy_missing_file(os.path.join(source, name), os.path.join(destination, name))
                else:
                    self._copy_missing_file(source, destination)
            except OSError as ex:
                logger.warning("Failed to copy %s to %s: %s", source, destination, ex)

    @staticmethod
    def _copy_missing_file(source: str, destination: str) -> None:
        if os.path.isfile(source) and not os.path.lexists(destination):
            logger.info("Copying %s to %s", source, destination)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.copy(source, destination)

    def get_command(self) -> list[str]:
        command = super().get_command()
        build_dir = self.get_build_dir()
        if build_dir:
            # The game definitions must match the build, so they are read from it
            games_file = os.path.join(build_dir, CONFIG_FOLDER, GAMES_FILE)
            if system.path_exists(games_file):
                command.append(GAMES_FILE_OPTION + games_file)
        return command

    def play(self) -> dict[str, Any]:
        launch_info = super().play()
        # Not the folder of the build: with its Config folder, Supermodel would write there
        launch_info["working_dir"] = get_data_dir()
        return launch_info
