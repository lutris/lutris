"""Support for the native Linux Epic Games Launcher (eglv2).

The native launcher keeps its state under
``$XDG_DATA_HOME/com.epicgames.eglv2``. In particular, ``installations.jsonl``
is an append-only journal with one JSON object per line; a later line replaces
an earlier line with the same ``installationId``. The format is internal to
Epic and may change, so parsing here is deliberately tolerant.
"""

import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gi.repository import Gio, GLib

from lutris.util.log import logger

DATA_DIR_NAME = "com.epicgames.eglv2"
INSTALLATIONS_FILE = "installations.jsonl"
LAUNCHER_EXECUTABLES = ("EpicGamesLauncher", "epic-games-launcher")
LAUNCHER_URI_SCHEME = "com.epicgames.launcher"
SUPPORTED_PLATFORMS = ("Linux", "Windows")


@dataclass(frozen=True)
class NativeEGSInstallation:
    """A game installed by the native Epic Games Launcher."""

    app_name: str
    namespace: str
    catalog_item_id: str
    install_dir: str
    platform: str
    launch_executable: str

    @property
    def is_native(self) -> bool:
        """Whether this installation is a native Linux build."""
        return self.platform == "Linux"

    @property
    def executable_path(self) -> str:
        """Absolute path to the game's executable, for native Linux builds."""
        return os.path.join(self.install_dir, self.launch_executable)

    @property
    def launch_uri(self) -> str:
        """URI that asks the launcher to start this installation."""
        app_id = f"{self.namespace}:{self.catalog_item_id}:{self.app_name}"
        return f"{LAUNCHER_URI_SCHEME}://apps/{app_id}?action=launch"


class NativeEGSLauncher:
    """Locate the native Epic Games Launcher and read its installed games."""

    def __init__(self, data_dir: str | None = None, launcher_path: str | None = None) -> None:
        self.data_dir = data_dir or self.default_data_dir()
        self.launcher_path = launcher_path or self.find_launcher()

    @staticmethod
    def default_data_dir() -> str:
        return os.path.join(GLib.get_user_data_dir(), DATA_DIR_NAME)

    @staticmethod
    def find_launcher() -> str | None:
        """Return the path to the native launcher, if it is installed."""
        scheme_handler = Gio.AppInfo.get_default_for_uri_scheme(LAUNCHER_URI_SCHEME)
        if scheme_handler:
            executable = scheme_handler.get_executable()
            # Flatpak's handler runs "flatpak run <app-id>"; that needs a whole
            # command, not just an executable path, so it is not supported yet.
            if executable and os.path.basename(executable) != "flatpak":
                path = shutil.which(executable)
                if path:
                    return path

        for executable in LAUNCHER_EXECUTABLES:
            path = shutil.which(executable)
            if path:
                return path
        return None

    @classmethod
    def is_available(cls) -> bool:
        """Whether the native launcher is installed on this machine."""
        return bool(cls.find_launcher())

    @property
    def installations_path(self) -> Path:
        return Path(self.data_dir, INSTALLATIONS_FILE)

    def iter_installations(self) -> Iterator[NativeEGSInstallation]:
        """Yield the complete, top-level games installed by the native launcher."""
        if not self.installations_path.is_file():
            logger.debug("No native Epic Games Launcher installations found in %s", self.installations_path)
            return

        records: dict[str, dict[str, Any]] = {}
        try:
            with self.installations_path.open(encoding="utf-8", errors="replace") as installations_file:
                for line_number, line in enumerate(installations_file, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning(
                            "Ignoring malformed native Epic Games Launcher record at %s:%s",
                            self.installations_path,
                            line_number,
                        )
                        continue
                    if not isinstance(record, dict):
                        continue
                    installation_id = record.get("installationId")
                    if not installation_id:
                        # The first line is a header with a format version.
                        continue
                    # The journal is append-only; the last record for an
                    # installation wins.
                    records[installation_id] = record
        except OSError as ex:
            logger.warning("Unable to read native Epic Games Launcher installations: %s", ex)
            return

        for record in records.values():
            installation = self.parse_installation(record)
            if installation:
                yield installation

    @staticmethod
    def parse_installation(record: dict[str, Any]) -> NativeEGSInstallation | None:
        """Convert a journal record to an installation, if it describes one."""
        if record.get("parentInstallationId"):
            # Downloadable content is installed alongside its parent game.
            return None
        if record.get("complete") is not True:
            return None

        platform = record.get("platform")
        if platform not in SUPPORTED_PLATFORMS:
            return None

        app_name = record.get("artifactId")
        namespace = record.get("namespace")
        catalog_item_id = record.get("itemId")
        install_dir = record.get("dir")
        launch_executable = record.get("launchExecutable")
        if not app_name or not namespace or not catalog_item_id or not install_dir:
            return None
        if not isinstance(install_dir, str) or not os.path.isdir(install_dir):
            return None

        if not isinstance(launch_executable, str):
            launch_executable = ""
        if platform == "Linux" and (
            not launch_executable or not os.path.isfile(os.path.join(install_dir, launch_executable))
        ):
            logger.warning("Native Epic Games Launcher game '%s' is missing its executable", app_name)
            return None

        return NativeEGSInstallation(
            app_name=str(app_name),
            namespace=str(namespace),
            catalog_item_id=str(catalog_item_id),
            install_dir=install_dir,
            platform=platform,
            launch_executable=launch_executable,
        )
