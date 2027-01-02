from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent
from unittest import TestCase
from unittest.mock import PropertyMock, patch

from lutris import settings
from lutris.config import write_game_config
from lutris.database import categories, games, schema, sql
from lutris.game import Game
from lutris.services.steam import SteamGame, SteamService
from lutris.util.steam.appmanifest import APP_STATE_FLAGS

APPID = "12345"
FULLY_INSTALLED = 1 << (APP_STATE_FLAGS.index("Fully Installed") - 1)
# With playtime, so the dedup at the end of add_installed_games() keeps the entry
PLAYTIME = 1.0
APPMANIFEST = dedent(
    """\
    "AppState"
    {
        "appid"       "%s"
        "name"        "Test Game"
        "StateFlags"  "%s"
    }
    """
)


class TestImportInstalledSteamGames(TestCase):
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
        self.steamapps = self.directory / "steamapps"
        self.steamapps.mkdir()
        SteamGame.new_from_steam_game({"appid": APPID, "name": "Test Game"}).save()
        for patcher in (
            patch.object(
                SteamService, "steamapps_paths", new_callable=PropertyMock, return_value=[str(self.steamapps)]
            ),
            # Don't touch the real desktop and Steam shortcuts when uninstalling
            patch("lutris.game.xdgshortcuts.remove_launcher"),
            patch("lutris.util.xdgshortcuts.get_launcher_path", self.get_launcher_path),
            patch("lutris.util.xdgshortcuts.get_menu_launcher_path", self.get_launcher_path),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("lutris.game.remove_steam_shortcut")
        self.remove_steam_shortcut = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("lutris.services.steam.sync_media")
        self.sync_media = patcher.start()
        self.addCleanup(patcher.stop)

    def get_launcher_path(self, slug, game_id):
        """Look for shortcuts in the test directory instead of on the real desktop"""
        return str(self.directory / f"{slug}-{game_id}.desktop")

    def set_installed_in_steam(self, installed):
        manifest = self.steamapps / ("appmanifest_%s.acf" % APPID)
        if installed:
            manifest.write_text(APPMANIFEST % (APPID, FULLY_INSTALLED), encoding="utf-8")
        else:
            manifest.unlink()

    def get_imported_games(self):
        return games.get_games(filters={"service": "steam", "service_id": APPID})

    def test_installed_game_is_imported_once(self):
        self.set_installed_in_steam(True)
        service = SteamService()
        service.add_installed_games()
        service.add_installed_games()

        imported = self.get_imported_games()
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0]["installed"], 1)
        self.assertEqual(Game(imported[0]["id"]).config.game_level["game"]["appid"], APPID)

    def test_game_reinstalled_in_steam_is_installed_again(self):
        service = SteamService()
        self.set_installed_in_steam(True)
        service.add_installed_games()
        self.set_installed_in_steam(False)
        service.add_installed_games()
        self.assertEqual(self.get_imported_games()[0]["installed"], 0)

        self.set_installed_in_steam(True)
        service.add_installed_games()

        imported = self.get_imported_games()
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0]["installed"], 1)
        self.assertEqual(imported[0]["runner"], "steam")
        game = Game(imported[0]["id"])
        self.assertTrue(game.is_installed)
        self.assertEqual(game.config.game_level["game"]["appid"], APPID)

    def test_reinstall_keeps_what_was_changed_in_lutris(self):
        service = SteamService()
        self.set_installed_in_steam(True)
        service.add_installed_games()
        self.set_installed_in_steam(False)
        service.add_installed_games()
        game_id = self.get_imported_games()[0]["id"]
        sql.db_update(
            settings.DB_PATH,
            "games",
            {"name": "Renamed Game", "slug": "renamed-game", "installed_at": None},
            {"id": game_id},
        )
        categories.add_game_to_category(game_id, categories.add_category("Shooters", ""))

        self.set_installed_in_steam(True)
        service.add_installed_games()

        game = games.get_game_by_field(game_id, "id")
        self.assertEqual(game["installed"], 1)
        self.assertEqual(game["name"], "Renamed Game")
        self.assertEqual(game["slug"], "renamed-game")
        self.assertIsNotNone(game["installed_at"])
        self.assertEqual(categories.get_category_names_in_game(game_id), ["Shooters"])
        self.assertEqual(self.sync_media.call_args.args[0], ["renamed-game"])

    def test_uninstalled_duplicate_is_left_alone_when_another_entry_is_installed(self):
        entry = {"name": "Test Game", "installer_slug": "steam-%s" % APPID, "service": "steam", "service_id": APPID}
        uninstalled_id = games.add_game(slug="test-game", installed=0, **entry)
        configpath = write_game_config("steam-%s" % APPID, {"game": {"appid": APPID}})
        installed_id = games.add_game(
            slug="test-game-2", installed=1, runner="steam", configpath=configpath, playtime=PLAYTIME, **entry
        )
        self.set_installed_in_steam(True)

        SteamService().add_installed_games()

        uninstalled = games.get_game_by_field(uninstalled_id, "id")
        self.assertIsNotNone(uninstalled)
        self.assertEqual(uninstalled["installed"], 0)
        self.assertEqual(games.get_game_by_field(installed_id, "id")["installed"], 1)

    def add_game_installed_by_lutris_installer(self, playtime=PLAYTIME):
        """Add a game the way a Lutris installer leaves it, with its own installer slug instead of steam-<appid>"""
        configpath = write_game_config("test-game-steam-1", {"game": {"appid": APPID}})
        return games.add_game(
            name="Test Game",
            slug="test-game",
            installer_slug="test-game-steam",
            runner="steam",
            installed=1,
            configpath=configpath,
            service="steam",
            service_id=APPID,
            playtime=playtime,
        )

    def test_game_installed_by_lutris_installer_is_not_imported_again(self):
        game_id = self.add_game_installed_by_lutris_installer()
        self.set_installed_in_steam(True)

        SteamService().add_installed_games()

        self.assertEqual([game["id"] for game in self.get_imported_games()], [game_id])
        self.remove_steam_shortcut.assert_not_called()

    def test_unplayed_game_installed_by_lutris_installer_is_kept(self):
        game_id = self.add_game_installed_by_lutris_installer(playtime=0)
        self.set_installed_in_steam(True)

        SteamService().add_installed_games()

        self.assertEqual([game["id"] for game in self.get_imported_games()], [game_id])
        self.assertEqual(games.get_game_by_field(game_id, "id")["installed"], 1)

    def test_game_installed_by_lutris_installer_is_installed_again(self):
        game_id = self.add_game_installed_by_lutris_installer()
        Game(game_id).uninstall()
        self.set_installed_in_steam(True)

        SteamService().add_installed_games()

        self.assertEqual([game["id"] for game in self.get_imported_games()], [game_id])
        game = Game(game_id)
        self.assertTrue(game.is_installed)
        self.assertEqual(game.runner_name, "steam")
        self.assertEqual(game.config.game_level["game"]["appid"], APPID)

    def add_steam_import(self, playtime=0.0, installed=1, configpath=None, **options):
        """Add an entry the way the Steam import creates it"""
        if not configpath:
            # The args keep the file names apart, which otherwise only differ by the time in seconds
            config_name = "steam-%s%s" % (APPID, options.get("args", ""))
            configpath = write_game_config(config_name, {"game": {"appid": APPID, **options}})
        return games.add_game(
            name="Test Game",
            slug="test-game-2",
            installer_slug="steam-%s" % APPID,
            runner="steam",
            installed=installed,
            configpath=configpath,
            service="steam",
            service_id=APPID,
            playtime=playtime,
        )

    def sync(self):
        """Sync a library that has the game installed in Steam, and return the ids of its entries"""
        self.set_installed_in_steam(True)
        SteamService().add_installed_games()
        return sorted((game["id"] for game in self.get_imported_games()), key=int)

    def assert_playable(self, game_id):
        game = Game(game_id)
        self.assertTrue(game.is_installed)
        self.assertTrue(Path(game.config.game_config_path).exists())
        self.assertEqual(game.config.game_level["game"]["appid"], APPID)

    def test_one_of_several_unplayed_duplicates_is_kept(self):
        self.add_steam_import()
        user_id = self.add_game_installed_by_lutris_installer(playtime=0)

        self.assertEqual(self.sync(), [user_id])
        self.assert_playable(user_id)

    def test_unplayed_installed_entry_is_kept_next_to_an_uninstalled_one(self):
        uninstalled_id = self.add_steam_import(installed=0)
        installed_id = self.add_game_installed_by_lutris_installer(playtime=0)

        self.assertEqual(self.sync(), [uninstalled_id, installed_id])
        self.assert_playable(installed_id)

    def test_played_import_is_merged_into_the_users_entry(self):
        """Steam's playtime is set on every entry of a game, so duplicates usually have some"""
        import_id = self.add_steam_import(playtime=5.0)
        user_id = self.add_game_installed_by_lutris_installer()
        games.update_existing(id=import_id, lastplayed=200, notes="From the import")
        games.update_existing(id=user_id, lastplayed=100, notes="From the user")
        for name in ("Shooters", "Coop"):
            categories.add_game_to_category(import_id, categories.add_category(name, ""))
        categories.add_game_to_category(user_id, categories.get_category_by_name("Coop").id)

        self.assertEqual(self.sync(), [user_id])
        self.assert_playable(user_id)
        game = games.get_game_by_field(user_id, "id")
        self.assertEqual(game["playtime"], 5.0)
        self.assertEqual(game["lastplayed"], 200)
        self.assertEqual(game["notes"], "From the user\n\nFrom the import")
        self.assertEqual(sorted(categories.get_category_names_in_game(user_id)), ["Coop", "Shooters"])

    def test_oldest_of_two_played_imports_is_kept(self):
        oldest_id = self.add_steam_import(playtime=PLAYTIME)
        shared_config = games.get_game_by_field(oldest_id, "id")["configpath"]
        self.add_steam_import(playtime=PLAYTIME, configpath=shared_config)

        self.assertEqual(self.sync(), [oldest_id])
        self.assert_playable(oldest_id)

    def test_entries_set_up_by_the_user_are_all_kept(self):
        for playtime in (0, PLAYTIME):
            with self.subTest(playtime=playtime):
                user_ids = [
                    self.add_game_installed_by_lutris_installer(playtime=playtime),
                    self.add_steam_import(playtime, args="-windowed"),
                    self.add_steam_import(playtime, args="-fullscreen"),
                ]
                self.add_steam_import(playtime)

                self.assertEqual(self.sync(), user_ids)
                for game_id in user_ids:
                    self.assert_playable(game_id)
                    games.delete_game(game_id)

    def test_config_shared_with_another_remaining_entry_is_kept(self):
        user_id = self.add_game_installed_by_lutris_installer()
        shared_config = write_game_config("shared", {"game": {"appid": APPID}})
        renamed_id = self.add_steam_import(playtime=PLAYTIME, configpath=shared_config)
        games.update_existing(id=renamed_id, name="My Name")
        self.add_steam_import(playtime=PLAYTIME, configpath=shared_config)

        self.assertEqual(self.sync(), [user_id, renamed_id])
        self.assert_playable(renamed_id)

    def test_import_the_user_changed_is_not_removed(self):
        """Renaming an entry or making a shortcut to it is lost if it is removed, so it must stay"""
        changes = {
            "name": lambda game_id: games.update_existing(id=game_id, name="My Name"),
            "sortname": lambda game_id: games.update_existing(id=game_id, sortname="Game, Test"),
            "shortcut": lambda game_id: Path(self.get_launcher_path("test-game-2", game_id)).touch(),
        }
        for change, apply_change in changes.items():
            with self.subTest(change=change):
                user_id = self.add_game_installed_by_lutris_installer()
                import_id = self.add_steam_import(playtime=PLAYTIME)
                apply_change(import_id)

                self.assertEqual(self.sync(), [user_id, import_id])
                games.delete_game(user_id)
                games.delete_game(import_id)

    def test_changed_import_is_kept_over_an_older_unchanged_one(self):
        self.add_steam_import(playtime=PLAYTIME)
        renamed_id = self.add_steam_import(playtime=PLAYTIME)
        games.update_existing(id=renamed_id, name="My Name")

        self.assertEqual(self.sync(), [renamed_id])
        self.assertEqual(games.get_game_by_field(renamed_id, "id")["name"], "My Name")
        self.assert_playable(renamed_id)

    def test_unplayed_import_is_removed_when_the_user_played_another(self):
        self.add_steam_import()
        played_id = self.add_game_installed_by_lutris_installer()

        self.assertEqual(self.sync(), [played_id])
        self.assert_playable(played_id)

    def test_merged_game_is_hidden_only_if_every_entry_was(self):
        hidden = categories.add_category(".hidden", "")
        for import_is_hidden in (False, True):
            with self.subTest(import_is_hidden=import_is_hidden):
                user_id = self.add_game_installed_by_lutris_installer()
                import_id = self.add_steam_import(playtime=PLAYTIME)
                categories.add_game_to_category(user_id, hidden)
                if import_is_hidden:
                    categories.add_game_to_category(import_id, hidden)

                self.assertEqual(self.sync(), [user_id])
                self.assertEqual(".hidden" in categories.get_category_names_in_game(user_id), import_is_hidden)
                games.delete_game(user_id)

    def test_wine_install_is_not_a_duplicate(self):
        """The Windows version can be installed next to the native one; they are different installs"""
        for playtime in (0, PLAYTIME):
            with self.subTest(playtime=playtime):
                native_id = self.add_steam_import(playtime=playtime)
                configpath = write_game_config("test-game-wine", {"game": {"exe": "/game.exe"}})
                wine_id = games.add_game(
                    name="Test Game",
                    slug="test-game",
                    installer_slug="test-game-windows",
                    runner="wine",
                    installed=1,
                    configpath=configpath,
                    service="steam",
                    service_id=APPID,
                    playtime=playtime,
                )

                self.assertEqual(self.sync(), [native_id, wine_id])
                self.assert_playable(native_id)
                self.remove_steam_shortcut.assert_not_called()
                games.delete_game(native_id)
                games.delete_game(wine_id)

    def add_steam_game_with_config(self, game_config, **fields):
        """Add an installed Steam entry with this "game" section in its config"""
        fields = {"service": "steam", "service_id": APPID, **fields}
        return games.add_game(
            name="Test Game",
            slug="test-game",
            installer_slug="test-game-steam",
            runner="steam",
            installed=1,
            configpath=write_game_config("test-game-steam", {"game": game_config}),
            playtime=PLAYTIME,
            **fields,
        )

    def test_missing_appid_is_restored_from_the_service_id(self):
        for game_config in ({}, {"appid": None}, {"appid": ""}):
            with self.subTest(game_config=game_config):
                game_id = self.add_steam_game_with_config({**game_config, "args": "-windowed"})

                self.assertEqual(self.sync(), [game_id])
                self.assert_playable(game_id)
                self.assertEqual(Game(game_id).config.game_level["game"]["args"], "-windowed")
                games.delete_game(game_id)

    def test_game_with_missing_appid_is_launched_by_its_service_id(self):
        for game_config in ({}, {"appid": ""}):
            with self.subTest(game_config=game_config):
                game_id = self.add_steam_game_with_config(game_config, service_id="2379780")
                with patch("lutris.runners.steam.steam.get_command", return_value=["steam"]):
                    command = Game(game_id).runner.play()["command"]
                self.assertEqual(command[-1], "steam://rungameid/2379780")
                games.delete_game(game_id)

    def test_missing_appid_is_restored_when_the_game_is_not_in_the_steam_library(self):
        """Steam leaves some games out of the library it reports, like unplayed free ones"""
        sql.db_delete(settings.DB_PATH, "service_games", "appid", APPID)
        game_id = self.add_steam_game_with_config({"appid": ""})

        self.assertEqual(self.sync(), [game_id])
        self.assert_playable(game_id)

    def test_missing_appid_is_restored_when_the_config_file_is_gone(self):
        game_id = self.add_steam_game_with_config({})
        Path(Game(game_id).config.game_config_path).unlink()

        self.assertEqual(self.sync(), [game_id])
        self.assert_playable(game_id)

    def test_explicit_appid_is_not_replaced_by_the_service_id(self):
        game_id = self.add_steam_game_with_config({"appid": APPID}, service_id="99999")
        self.set_installed_in_steam(True)

        SteamService().add_installed_games()

        self.assert_playable(game_id)

    def test_entry_without_any_steam_id_is_left_alone(self):
        for game_config in ({"args": "-windowed"}, {"appid": "", "args": "-windowed"}):
            with self.subTest(game_config=game_config):
                game_id = self.add_steam_game_with_config(game_config, service=None, service_id=None)
                self.set_installed_in_steam(True)

                SteamService().add_installed_games()

                game = Game(game_id)
                self.assertTrue(game.is_installed)
                self.assertEqual(game.config.game_level["game"], game_config)

    def test_entry_without_appid_is_left_alone_when_steam_does_not_have_the_game(self):
        """It may start without Steam, so it can't be assumed to be uninstalled"""
        game_id = self.add_steam_game_with_config({"run_without_steam": True})

        SteamService().add_installed_games()

        game = Game(game_id)
        self.assertTrue(game.is_installed)
        self.assertEqual(game.config.game_level["game"], {"run_without_steam": True})
