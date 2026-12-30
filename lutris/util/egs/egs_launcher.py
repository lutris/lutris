"""Interact with an exiting EGS install"""

import glob
import json
import os
from collections.abc import Iterator
from typing import Optional

from lutris.util.log import logger


class EGSLauncher:
    manifests_paths = "ProgramData/Epic/EpicGamesLauncher/Data/Manifests"
    # The new launcher (com.epicgames.eglv2) is installed per user and removes the manifests above
    installations_path = "AppData/Local/com.epicgames.eglv2/installations.jsonl"
    new_launcher_path = "AppData/Local/Epic Games/Launcher/EpicGamesLauncher.exe"

    def __init__(self, prefix_path):
        self.prefix_path = prefix_path

    def _find_in_user_directories(self, path: str) -> list[str]:
        """Return the paths of the file in all user directories that have it"""
        user_paths = glob.glob(os.path.join(glob.escape(self.prefix_path), "drive_c/users/*"))
        # Lutris links user directories to each other. In a copied or moved prefix, these links
        # still lead to the original one.
        paths = [os.path.join(user_path, path) for user_path in user_paths if not os.path.islink(user_path)]
        return [path for path in paths if os.path.exists(path)]

    def get_new_launcher_exe(self) -> Optional[str]:
        """Return the path of the new launcher, or None if it hasn't replaced the old one in the prefix"""
        # The old launcher is in use as long as it has manifests. The executables don't show this: the new
        # one is installed before it takes over the manifests, and the old one can be left behind.
        if glob.glob(os.path.join(glob.escape(self.prefix_path), "drive_c", self.manifests_paths, "*.item")):
            return None
        paths = self._find_in_user_directories(self.new_launcher_path)
        return paths[0] if paths else None

    def iter_installed_app_names(self) -> Iterator[str]:
        """Yield the app names of the installed base games, for the old and the new launcher; they can repeat"""
        manifests_path = os.path.join(self.prefix_path, "drive_c", self.manifests_paths)
        installations_paths = self._find_in_user_directories(self.installations_path)
        if os.path.exists(manifests_path):
            yield from self._iter_manifests(manifests_path)
        elif not installations_paths:
            logger.warning("No list of installed EGS games found in %s", self.prefix_path)
        for path in installations_paths:
            yield from self._iter_installations(path)

    @staticmethod
    def _iter_manifests(manifests_path: str) -> Iterator[str]:
        for manifest in os.listdir(manifests_path):
            if not manifest.endswith(".item"):
                continue
            with open(os.path.join(manifests_path, manifest), encoding="utf-8") as manifest_file:
                manifest_content = json.loads(manifest_file.read())
            if manifest_content["MainGameAppName"] not in ("", manifest_content["AppName"]):
                continue
            yield manifest_content["AppName"]

    @staticmethod
    def _iter_installations(path: str) -> Iterator[str]:
        """Read the journal of the new launcher: the last line for an installationId is the current one,
        and uninstalling a game appends a line without "complete"."""
        installations = {}
        with open(path, encoding="utf-8", errors="replace") as installations_file:
            for line in installations_file:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:  # the launcher might be writing this line right now
                    logger.warning("Skipping an incomplete line in %s", path)
                    continue
                if "installationId" in record:  # not in the header line
                    installations[record["installationId"]] = record
        for record in installations.values():
            if record.get("complete") and not record.get("parentInstallationId"):
                yield record["artifactId"]
