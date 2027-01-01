import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from lutris import settings
from lutris.config import LutrisConfig, write_game_config
from lutris.database import games, schema
from lutris.services.egs import EGSGame, EpicGamesStoreService
from lutris.util.egs.egs_launcher import EGSLauncher
from lutris.util.egs.native_egs import NativeEGSLauncher


class TestImportInstalledEGSGames(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        for name, value in {"DB_PATH": str(self.directory / "pga.db"), "CONFIG_DIR": str(self.directory)}.items():
            patcher = patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        schema.syncdb()
        self.assertTrue((self.directory / "pga.db").is_file())
        (self.directory / "games").mkdir()
        self.prefix = self.directory / "prefix"
        self.manifests_path = self.prefix / "drive_c" / EGSLauncher.manifests_paths
        self.manifests_path.mkdir(parents=True)
        configpath = write_game_config("epic-games-store", {"game": {"exe": "EpicGamesLauncher.exe"}, "wine": {}})
        games.add_game(
            name="Epic Games Store",
            slug="epic-games-store",
            runner="wine",
            directory=str(self.prefix / "drive_c" / "Epic Games"),
            configpath=configpath,
        )
        # Keep this test independent of a native launcher installed on the
        # machine running the tests.
        patcher = patch.object(EpicGamesStoreService, "get_launcher_mode", return_value="wine")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_empty_parent_base_game_is_imported_once_and_dlc_is_not_imported(self):
        for app_name, title, parent in (
            ("base-game", "Base Game", ""),
            ("matching-game", "Matching Game", "matching-game"),
            ("dlc", "DLC", "base-game"),
        ):
            EGSGame.new_from_api(
                {"appName": app_name, "title": title, "namespace": "namespace", "catalogItemId": app_name + "-item"}
            ).save()
            manifest = {"AppName": app_name, "MainGameAppName": parent}
            (self.manifests_path / (app_name + ".item")).write_text(json.dumps(manifest), encoding="utf-8")

        with patch("lutris.services.egs.sync_media") as sync_media:
            service = EpicGamesStoreService()
            service.add_installed_games()
            self.assertCountEqual(sync_media.call_args.args[0], ["base-game", "matching-game"])
            imported = games.get_games(filters={"service": "egs"})
            service.add_installed_games()
            self.assertEqual(sync_media.call_args.args[0], [])
            self.assertEqual(games.get_games(filters={"service": "egs"}), imported)

        self.assertCountEqual([game["service_id"] for game in imported], ["base-game", "matching-game"])
        for game in imported:
            with self.subTest(app_name=game["service_id"]):
                self.assertEqual(game["installed"], 1)
                self.assertEqual(game["runner"], "wine")
                self.assertTrue((self.directory / "games" / (game["configpath"] + ".yml")).is_file())
                config = LutrisConfig(game_config_id=game["configpath"]).game_level
                self.assertEqual(config["game"]["exe"], "EpicGamesLauncher.exe")
                self.assertIn(
                    f"namespace%3A{game['service_id']}-item%3A{game['service_id']}?action=launch",
                    config["game"]["args"],
                )


class TestImportNativeEGSGames(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        for name, value in {"DB_PATH": str(self.directory / "pga.db"), "CONFIG_DIR": str(self.directory)}.items():
            patcher = patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        schema.syncdb()
        (self.directory / "games").mkdir()

        self.data_dir = self.directory / "eglv2"
        self.data_dir.mkdir()
        self.launcher_path = self.directory / "EpicGamesLauncher"
        self.launcher_path.write_text("#!/bin/sh\n", encoding="utf-8")

        for patcher in (
            patch.object(NativeEGSLauncher, "default_data_dir", return_value=str(self.data_dir)),
            patch.object(NativeEGSLauncher, "find_launcher", return_value=str(self.launcher_path)),
            patch.object(EpicGamesStoreService, "get_launcher_mode", return_value="native"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.windows_dir = self.directory / "Satisfactory"
        self.windows_dir.mkdir()
        self.native_dir = self.directory / "NativeGame"
        self.native_executable = self.native_dir / "bin" / "NativeGame"
        self.native_executable.parent.mkdir(parents=True)
        self.native_executable.write_text("", encoding="utf-8")

    def create_service_game(self, app_name, title, namespace, catalog_item_id):
        EGSGame.new_from_api(
            {
                "appName": app_name,
                "title": title,
                "namespace": namespace,
                "catalogItemId": catalog_item_id,
            }
        ).save()

    def write_installations(self, records):
        lines = [json.dumps({"version": 1, "entries": len(records)})]
        lines.extend(json.dumps(record) for record in records)
        (self.data_dir / "installations.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def make_installation(self, **overrides):
        record = {
            "installationId": "windows-install",
            "complete": True,
            "dir": str(self.windows_dir),
            "platform": "Windows",
            "namespace": "crab",
            "itemId": "crab-item",
            "artifactId": "CrabEA",
            "launchExecutable": "FactoryGameEGS.exe",
        }
        record.update(overrides)
        return record

    def test_native_launcher_games_are_imported_for_both_platforms(self):
        self.create_service_game("CrabEA", "Satisfactory", "crab", "crab-item")
        self.create_service_game("NativeGame", "Native Game", "native", "native-item")
        self.write_installations(
            [
                self.make_installation(),
                self.make_installation(
                    installationId="native-install",
                    dir=str(self.native_dir),
                    platform="Linux",
                    namespace="native",
                    itemId="native-item",
                    artifactId="NativeGame",
                    launchExecutable="bin/NativeGame",
                ),
                self.make_installation(installationId="dlc-install", parentInstallationId="windows-install"),
            ]
        )

        with patch("lutris.services.egs.sync_media") as sync_media:
            service = EpicGamesStoreService()
            service.add_installed_games()
            self.assertCountEqual(sync_media.call_args.args[0], ["satisfactory", "native-game"])
            imported = games.get_games(filters={"service": "egs"})
            service.add_installed_games()
            self.assertEqual(sync_media.call_args.args[0], [])
            self.assertEqual(games.get_games(filters={"service": "egs"}), imported)

        self.assertCountEqual([game["service_id"] for game in imported], ["CrabEA", "NativeGame"])
        imported_by_appid = {game["service_id"]: game for game in imported}
        for game in imported:
            with self.subTest(app_name=game["service_id"]):
                self.assertEqual(game["installed"], 1)
                self.assertEqual(game["runner"], "linux")
                self.assertTrue((self.directory / "games" / (game["configpath"] + ".yml")).is_file())

        windows_config = LutrisConfig(game_config_id=imported_by_appid["CrabEA"]["configpath"]).game_level
        self.assertEqual(windows_config["game"]["exe"], str(self.launcher_path))
        self.assertEqual(
            windows_config["game"]["args"],
            "com.epicgames.launcher://apps/crab:crab-item:CrabEA?action=launch",
        )
        self.assertEqual(windows_config["game"]["working_dir"], str(self.windows_dir))

        native_config = LutrisConfig(game_config_id=imported_by_appid["NativeGame"]["configpath"]).game_level
        self.assertEqual(native_config["game"]["exe"], str(self.native_executable))
        self.assertNotIn("args", native_config["game"])

    def test_installation_is_matched_by_namespace_and_catalog_item(self):
        self.create_service_game("RenamedApp", "Renamed Game", "namespace", "catalog-item")
        self.write_installations(
            [
                self.make_installation(
                    namespace="namespace",
                    itemId="catalog-item",
                    artifactId="unexpected-artifact",
                )
            ]
        )

        service = EpicGamesStoreService()
        with patch("lutris.services.egs.sync_media"):
            service.add_installed_games()

        imported = games.get_games(filters={"service": "egs"})
        self.assertEqual([game["service_id"] for game in imported], ["RenamedApp"])
        config = LutrisConfig(game_config_id=imported[0]["configpath"]).game_level
        self.assertEqual(
            config["game"]["args"],
            "com.epicgames.launcher://apps/namespace:catalog-item:unexpected-artifact?action=launch",
        )

    def test_native_client_is_used_for_run_and_install(self):
        service = EpicGamesStoreService()
        self.assertTrue(service.is_launchable())
        self.assertTrue(service.is_launcher_installed())
        with (
            patch("lutris.services.egs.NoticeDialog") as notice_dialog,
            patch("lutris.services.egs.system.spawn") as spawn,
        ):
            service.install({"name": "Fortnite", "appid": "Fortnite"})
            notice_dialog.assert_called_once()
            spawn.assert_called_once_with([str(self.launcher_path)])
            service.run(None)
        self.assertEqual(spawn.call_count, 2)


class TestLauncherSelection(TestCase):
    def test_native_launcher_is_the_default_when_available(self):
        with (
            patch.object(NativeEGSLauncher, "find_launcher", return_value="/usr/bin/EpicGamesLauncher"),
            patch.object(settings, "read_setting", return_value=""),
        ):
            service = EpicGamesStoreService()
            self.assertEqual(service.get_launcher_mode(), "native")

    def test_falls_back_to_wine_when_the_native_launcher_is_missing(self):
        with (
            patch.object(NativeEGSLauncher, "find_launcher", return_value=None),
            patch.object(settings, "read_setting", return_value="native"),
        ):
            service = EpicGamesStoreService()
            self.assertEqual(service.get_launcher_mode(), "wine")

    def test_stored_wine_selection_is_kept(self):
        with (
            patch.object(NativeEGSLauncher, "find_launcher", return_value="/usr/bin/EpicGamesLauncher"),
            patch.object(settings, "read_setting", return_value="wine"),
        ):
            service = EpicGamesStoreService()
            self.assertEqual(service.get_launcher_mode(), "wine")
class TestEGSLibraryDetails(TestCase):
    def test_empty_compatible_apps_is_not_an_editor_resource(self):
        game = {"title": "Control", "entitlementType": "EXECUTABLE", "releaseInfo": [{"compatibleApps": []}]}
        self.assertFalse(EpicGamesStoreService.is_editor_resource(game))

    def test_compatible_apps_is_an_editor_resource(self):
        asset = {"title": "Asset", "entitlementType": "EXECUTABLE", "releaseInfo": [{"compatibleApps": ["UE_5.4"]}]}
        self.assertTrue(EpicGamesStoreService.is_editor_resource(asset))

    def test_batched_details_repeat_the_id_parameter(self):
        service = EpicGamesStoreService.__new__(EpicGamesStoreService)
        service.session = MagicMock()
        service.session.get.return_value.status_code = 200
        service.session.get.return_value.json.return_value = {"game": {"title": "Game"}, "dlc": {"title": "DLC"}}
        records = [
            {"namespace": "namespace", "catalogItemId": "game"},
            {"namespace": "namespace", "catalogItemId": "dlc"},
        ]

        details = service._get_batched_game_details(records)

        self.assertEqual(details, {"game": {"title": "Game"}, "dlc": {"title": "DLC"}})
        service.session.get.assert_called_once()
        url = requests.Request("GET", "https://example.com", params=service.session.get.call_args.kwargs["params"])
        self.assertIn("id=game&id=dlc", url.prepare().url)
