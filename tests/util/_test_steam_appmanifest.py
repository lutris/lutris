import os
import tempfile
from unittest import TestCase

from lutris.util.steam.appmanifest import AppManifest

APPMANIFEST = """\
"AppState"
{
\t"appid"\t\t"12345"
\t"name"\t\t"Test Game"
\t"StateFlags"\t\t"%s"
}
"""

FULLY_INSTALLED = 1 << 2
VALIDATING = 1 << 17
DOWNLOADING = 1 << 20
STAGING = 1 << 21


class TestAppManifestStates(TestCase):
    def _get_manifest(self, state_flags):
        steamapps_dir = tempfile.TemporaryDirectory()
        self.addCleanup(steamapps_dir.cleanup)
        appmanifest_path = os.path.join(steamapps_dir.name, "appmanifest_12345.acf")
        with open(appmanifest_path, "w", encoding="utf-8") as appmanifest_file:
            appmanifest_file.write(APPMANIFEST % state_flags)
        return AppManifest(appmanifest_path)

    def test_flags_up_to_backup_running(self):
        manifest = self._get_manifest(FULLY_INSTALLED | (1 << 6))
        self.assertEqual(manifest.states, ["Fully Installed", "AppRunning"])

    def test_flags_after_the_unused_bits(self):
        manifest = self._get_manifest(FULLY_INSTALLED | VALIDATING | DOWNLOADING)
        self.assertEqual(manifest.states, ["Fully Installed", "Validating", "Downloading"])

    def test_highest_flags_do_not_raise(self):
        manifest = self._get_manifest(FULLY_INSTALLED | STAGING | (1 << 22) | (1 << 23))
        self.assertEqual(manifest.states, ["Fully Installed", "Staging", "Committing", "Update Stopping"])
        self.assertTrue(manifest.is_installed())

    def test_unknown_flags_are_ignored(self):
        manifest = self._get_manifest(FULLY_INSTALLED | (1 << 14) | (1 << 30))
        self.assertEqual(manifest.states, ["Fully Installed"])
