import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from lutris.util.egs.native_egs import NativeEGSLauncher


class TestNativeEGSLauncher(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.launcher = NativeEGSLauncher(data_dir=str(self.directory), launcher_path="/usr/bin/EpicGamesLauncher")

    def write_installations(self, records, filename="installations.jsonl"):
        lines = [json.dumps({"version": 1, "writtenAt": "2026-12-08T10:15:43Z", "entries": len(records)})]
        lines.extend(json.dumps(record) for record in records)
        (self.directory / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def make_installation(self, **overrides):
        install_dir = self.directory / "games" / "satisfactory"
        install_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "installationId": "install-1",
            "complete": True,
            "dir": str(install_dir),
            "platform": "Windows",
            "namespace": "crab",
            "itemId": "b915dfe8dcf74770841c82a4162dc954",
            "artifactId": "CrabEA",
            "launchExecutable": "FactoryGameEGS.exe",
            "launchCommand": "",
            "version": "523335.628",
        }
        record.update(overrides)
        return record

    def test_complete_installation_is_parsed(self):
        self.write_installations([self.make_installation()])

        installations = list(self.launcher.iter_installations())

        self.assertEqual(len(installations), 1)
        installation = installations[0]
        self.assertEqual(installation.app_name, "CrabEA")
        self.assertEqual(installation.namespace, "crab")
        self.assertEqual(installation.catalog_item_id, "b915dfe8dcf74770841c82a4162dc954")
        self.assertEqual(installation.platform, "Windows")
        self.assertFalse(installation.is_native)
        self.assertEqual(
            installation.launch_uri,
            "com.epicgames.launcher://apps/crab:b915dfe8dcf74770841c82a4162dc954:CrabEA?action=launch",
        )

    def test_last_record_for_an_installation_wins(self):
        first_dir = self.directory / "games" / "first"
        last_dir = self.directory / "games" / "last"
        first_dir.mkdir(parents=True)
        last_dir.mkdir(parents=True)
        self.write_installations(
            [
                self.make_installation(complete=False),
                self.make_installation(dir=str(first_dir)),
                self.make_installation(dir=str(last_dir)),
            ]
        )

        installations = list(self.launcher.iter_installations())

        self.assertEqual(len(installations), 1)
        self.assertEqual(installations[0].install_dir, str(last_dir))

    def test_incomplete_addons_and_missing_directories_are_skipped(self):
        missing_dir = self.directory / "games" / "missing"
        self.write_installations(
            [
                self.make_installation(installationId="incomplete", complete=False),
                self.make_installation(installationId="addon", parentInstallationId="install-1"),
                self.make_installation(installationId="missing", dir=str(missing_dir)),
                self.make_installation(installationId="unsupported", platform="Mac"),
            ]
        )

        self.assertEqual(list(self.launcher.iter_installations()), [])

    def test_native_game_needs_its_executable(self):
        install_dir = self.directory / "games" / "native"
        install_dir.mkdir(parents=True)
        self.write_installations(
            [
                self.make_installation(
                    installationId="missing-exe",
                    platform="Linux",
                    dir=str(install_dir),
                    launchExecutable="Game",
                )
            ]
        )
        self.assertEqual(list(self.launcher.iter_installations()), [])

        (install_dir / "Game").write_text("", encoding="utf-8")
        installations = list(self.launcher.iter_installations())
        self.assertEqual(len(installations), 1)
        self.assertEqual(installations[0].executable_path, str(install_dir / "Game"))
        self.assertTrue(installations[0].is_native)

    def test_malformed_lines_are_ignored(self):
        good = self.make_installation()
        lines = [
            json.dumps({"version": 1}),
            "not json",
            json.dumps(good),
            json.dumps([1, 2, 3]),
        ]
        (self.directory / "installations.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

        installations = list(self.launcher.iter_installations())
        self.assertEqual(len(installations), 1)
        self.assertEqual(installations[0].app_name, "CrabEA")

    def test_missing_installations_file_is_empty(self):
        self.assertEqual(list(self.launcher.iter_installations()), [])
