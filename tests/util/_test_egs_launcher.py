import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from lutris.util.egs.egs_launcher import EGSLauncher


class TestEGSLauncher(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.launcher = EGSLauncher(directory.name)
        self.manifests_path = Path(directory.name, "drive_c", EGSLauncher.manifests_paths)
        self.manifests_path.mkdir(parents=True)

    def write_manifest(self, manifest, filename="game.item"):
        (self.manifests_path / filename).write_text(json.dumps(manifest), encoding="utf-8")

    def test_base_game_with_empty_parent_is_included(self):
        manifest = {"AppName": "caravan-sandwitch", "MainGameAppName": "", "DisplayName": "Caravan SandWitch"}
        self.write_manifest(manifest)

        self.assertEqual(list(self.launcher.iter_installed_app_names()), [manifest["AppName"]])

    def test_base_game_with_matching_parent_is_included(self):
        manifest = {"AppName": "base-game", "MainGameAppName": "base-game"}
        self.write_manifest(manifest)

        self.assertEqual(list(self.launcher.iter_installed_app_names()), [manifest["AppName"]])

    def test_dlc_with_different_parent_is_excluded(self):
        self.write_manifest({"AppName": "dlc", "MainGameAppName": "base-game"})

        self.assertEqual(list(self.launcher.iter_installed_app_names()), [])

    def test_null_parent_is_excluded(self):
        self.write_manifest({"AppName": "base-game", "MainGameAppName": None})

        self.assertEqual(list(self.launcher.iter_installed_app_names()), [])

    def test_non_manifest_files_are_ignored(self):
        (self.manifests_path / "ignored.txt").write_text("not json", encoding="utf-8")

        self.assertEqual(list(self.launcher.iter_installed_app_names()), [])

    def test_new_launcher_journal(self):
        prefix = Path(self.launcher.prefix_path)
        journal = prefix / "drive_c/users/steamuser" / EGSLauncher.installations_path
        journal.parent.mkdir(parents=True)
        records = [
            {"version": 1, "entries": 7},
            {"installationId": "1", "artifactId": "game", "complete": False},
            {"installationId": "1", "artifactId": "game", "complete": True},
            {"installationId": "2", "artifactId": "dlc", "complete": True, "parentInstallationId": "1"},
            {"installationId": "3", "artifactId": "unfinished", "complete": False},
            {"installationId": "4", "artifactId": "uninstalled", "complete": True},
            {"installationId": "4", "deleted": True},
        ]
        lines = [json.dumps(record) for record in records] + ['{"installationId": "1", "artifa']
        journal.write_text("\n".join(lines), encoding="utf-8")
        # In a copied prefix, a linked user directory leads to the original prefix
        original_journal = prefix / "original" / EGSLauncher.installations_path
        original_journal.parent.mkdir(parents=True)
        original_journal.write_text('{"installationId": "5", "artifactId": "original", "complete": true}')
        (prefix / "drive_c/users/linked").symlink_to(prefix / "original")
        self.manifests_path.rmdir()

        self.assertEqual(list(self.launcher.iter_installed_app_names()), ["game"])

    def test_new_launcher_exe(self):
        """The path stays below the given prefix path, but uses the real user directory"""
        prefix = Path(self.launcher.prefix_path)
        new_exe = Path("drive_c/users/steamuser", EGSLauncher.new_launcher_path)
        (prefix / new_exe).parent.mkdir(parents=True)
        (prefix / new_exe).touch()
        (prefix / "drive_c/users/linked").symlink_to("steamuser")
        (prefix / "linked-prefix").symlink_to(prefix)
        launcher = EGSLauncher(str(prefix / "linked-prefix"))

        self.assertEqual(launcher.get_new_launcher_exe(), str(prefix / "linked-prefix" / new_exe))
        self.write_manifest({"AppName": "game", "MainGameAppName": ""})
        self.assertIsNone(launcher.get_new_launcher_exe())
