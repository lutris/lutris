import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from lutris import settings
from lutris.config import LutrisConfig, write_game_config
from lutris.database import games, schema
from lutris.game import Game
from lutris.services.egs import EGSGame, EpicGamesStoreService
from lutris.util.egs.egs_launcher import EGSLauncher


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
            directory=str(self.prefix),
            configpath=configpath,
            installed=1,
        )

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

    def test_nothing_is_imported_when_the_launcher_is_uninstalled(self):
        """Uninstalling the EGS entry keeps its directory, but not its runner and config"""
        egs_game = games.get_game_by_field("epic-games-store", "slug")
        games.add_or_update(id=egs_game["id"], installed=0, runner="")
        EGSGame.new_from_api({"appName": "game", "title": "Game", "namespace": "n", "catalogItemId": "i"}).save()
        manifest = {"AppName": "game", "MainGameAppName": ""}
        (self.manifests_path / "game.item").write_text(json.dumps(manifest), encoding="utf-8")

        with patch("lutris.services.egs.sync_media"):
            EpicGamesStoreService().add_installed_games()

        self.assertEqual(games.get_games(filters={"service": "egs"}), [])

    def test_existing_games_are_updated_for_the_new_launcher(self):
        egs_game = Game(games.get_game_by_field("epic-games-store", "slug")["id"])
        old_link = "-opengl -com.epicgames.launcher://apps/game?action=launch"
        new_link = "-opengl com.epicgames.launcher://apps/game?action=launch"
        configpaths = {"store": egs_game.game_config_id}
        for name, directory, game_config in (
            ("game", self.prefix, {"exe": "EpicGamesLauncher.exe", "args": old_link}),
            ("own-exe", self.prefix, {"exe": "drive_c/game.exe", "args": "-windowed"}),
            ("other-prefix", self.directory / "other", {"exe": "EpicGamesLauncher.exe", "args": old_link}),
        ):
            configpaths[name] = write_game_config(name, {"game": game_config, "wine": {"version": "x"}})
            # Without a service, like a duplicated game
            games.add_game(
                name=name, runner="wine", directory=str(directory), configpath=configpaths[name], installed=1
            )

        new_exe = self.prefix / "drive_c/users/steamuser" / EGSLauncher.new_launcher_path
        new_exe.parent.mkdir(parents=True)
        new_exe.touch()
        # The old executable can be left behind
        (self.prefix / "EpicGamesLauncher.exe").touch()

        # The launcher is running
        application = MagicMock()
        application.get_game_by_id.side_effect = lambda game_id: egs_game if game_id == egs_game.id else Game(game_id)
        with (
            patch("lutris.services.egs.sync_media"),
            patch("lutris.services.egs.Gio.Application.get_default", return_value=application),
            patch("lutris.game.GAME_UPDATED") as game_updated,
        ):
            EpicGamesStoreService().add_installed_games()

        updated_games = [call.args[0] for call in game_updated.fire.mock_calls]
        self.assertCountEqual([game.name for game in updated_games], ["Epic Games Store", "game"])
        self.assertTrue(any(game is egs_game for game in updated_games))
        configs = {name: LutrisConfig(game_config_id=path).game_level for name, path in configpaths.items()}
        self.assertEqual(configs["store"]["game"]["exe"], str(new_exe))
        self.assertEqual(configs["game"]["game"], {"exe": str(new_exe), "args": new_link})
        self.assertEqual(configs["game"]["wine"], {"version": "x"})
        self.assertEqual(configs["own-exe"]["game"], {"exe": "drive_c/game.exe", "args": "-windowed"})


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

    def test_link_has_no_leading_dash(self):
        """The new launcher ignores -com.epicgames.launcher://"""
        args = EpicGamesStoreService.get_launch_arguments("game")
        self.assertEqual(args.split()[-1], "com.epicgames.launcher://apps/game?action=launch")
