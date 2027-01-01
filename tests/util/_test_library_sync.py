import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris import settings
from lutris.database import categories, games, schema
from lutris.util.http import HTTPError
from lutris.util.library_sync import DUPLICATES_MERGED_SETTING, LibrarySyncer
from lutris.util.merge_games import merge_library_data
from lutris.util.settings import SettingsIO


def remote_game(runner="", platform="", playtime=0.0):
    return {
        "name": "Test Game",
        "slug": "test-game",
        "runner": runner,
        "platform": platform,
        "playtime": playtime,
        "lastplayed": 0,
        "service": "",
        "service_id": "",
        "categories": [],
    }


class TestSyncLocalLibrary(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(settings, "DB_PATH", str(Path(directory.name) / "pga.db"))
        patcher.start()
        self.addCleanup(patcher.stop)
        schema.syncdb()
        # Keep the settings in the test directory, too
        test_settings = SettingsIO(str(Path(directory.name) / "lutris.conf"))
        for name in ("read_setting", "read_bool_setting", "write_setting"):
            patcher = patch.object(settings, name, getattr(test_settings, name))
            patcher.start()
            self.addCleanup(patcher.stop)

    def sync(self, remote_library, post_error=None):
        """Sync with a remote library, and return the games that were sent to it"""
        request = MagicMock()
        request.json = remote_library
        request.post.side_effect = post_error
        with patch.object(LibrarySyncer, "_get_request", return_value=request):
            LibrarySyncer().sync_local_library()
        return json.loads(request.post.call_args.kwargs["data"])

    def get_local_games(self):
        return games.get_games_where(slug="test-game")

    def test_remote_game_is_added(self):
        self.sync([remote_game(runner="wine", platform="Windows")])

        self.assertEqual(len(self.get_local_games()), 1)

    def test_remote_records_with_the_same_slug_are_added_once(self):
        self.sync([remote_game(runner="wine", platform="Windows", playtime=5.0), remote_game()])

        local_games = self.get_local_games()
        self.assertEqual(len(local_games), 1)
        self.assertEqual(local_games[0]["runner"], "wine")

    def add_record(self, **fields):
        """Add an entry the way the sync creates it from a remote record"""
        return games.add_game(**{"name": "Test Game", "slug": "test-game", "installed": 0, **fields})

    def get_local_ids(self):
        return sorted((game["id"] for game in self.get_local_games()), key=int)

    def test_existing_duplicate_records_are_merged(self):
        oldest_id = self.add_record(runner="wine", platform="Windows", playtime=2.0, lastplayed=100)
        duplicate_id = self.add_record(runner="linux", platform="Linux", playtime=5.0, lastplayed=50)
        categories.add_game_to_category(duplicate_id, categories.add_category("Shooters", ""))
        remote_library = [remote_game(runner="linux", platform="Linux", playtime=5.0)]

        self.sync(remote_library)
        self.assertEqual(self.get_local_ids(), [oldest_id])
        # The remote library still has the record of the duplicate, but it must not come back
        self.sync(remote_library)

        self.assertEqual(self.get_local_ids(), [oldest_id])
        game = self.get_local_games()[0]
        self.assertEqual(game["playtime"], 5.0)
        self.assertEqual(game["lastplayed"], 100)
        self.assertEqual(categories.get_category_names_in_game(oldest_id), ["Shooters"])

    def test_record_is_merged_into_the_installed_game(self):
        self.add_record(runner="wine", platform="Windows", playtime=5.0)
        installed_id = self.add_record(runner="linux", installed=1, configpath="test-game-1", playtime=1.0)

        self.sync([])

        self.assertEqual(self.get_local_ids(), [installed_id])
        self.assertEqual(self.get_local_games()[0]["playtime"], 5.0)
        self.assertEqual(self.get_local_games()[0]["installed"], 1)

    def test_merged_game_is_sent_even_if_not_played_since_the_last_sync(self):
        self.add_record(runner="wine", playtime=5.0)
        self.add_record(runner="linux")
        # A last sync in the far future, so neither game counts as changed
        settings.write_setting("last_library_sync_at", 99999999999)

        # If the server doesn't get the merged game, it must be sent again
        for post_error in (HTTPError("Server not reachable"), None):
            with self.subTest(post_error=post_error):
                sent_games = self.sync([], post_error=post_error)
                self.assertEqual([(game["slug"], game["runner"]) for game in sent_games], [("test-game", "wine")])

    def test_failed_merge_does_not_block_the_sync(self):
        merged_id = self.add_record(runner="wine", platform="Windows")
        duplicate_id = self.add_record(runner="linux")
        categories.add_game_to_category(duplicate_id, categories.add_category("Shooters", ""))
        self.add_record(name="Unlucky Game", slug="unlucky-game", runner="wine")
        broken_id = self.add_record(name="Unlucky Game", slug="unlucky-game", runner="linux")
        # A last sync in the far future, so no game counts as changed
        settings.write_setting("last_library_sync_at", 99999999999)

        def fail_for_broken_game(source, target):
            if source.id == broken_id:
                raise ValueError("Unexpected data")
            merge_library_data(source, target)

        with patch("lutris.util.library_sync.merge_library_data", side_effect=fail_for_broken_game):
            sent_games = self.sync([{**remote_game(), "name": "New Game", "slug": "new-game"}])

        # The sync did its work, and got the category of the game that was merged before the failure
        self.assertEqual(len(games.get_games_where(slug="new-game")), 1)
        self.assertEqual(self.get_local_ids(), [merged_id])
        self.assertIn(("test-game", ["Shooters"]), [(game["slug"], game["categories"]) for game in sent_games])
        self.assertEqual(len(games.get_games_where(slug="unlucky-game")), 2)

        # The merge is tried again
        self.sync([])
        self.assertEqual(len(games.get_games_where(slug="unlucky-game")), 1)

    def test_duplicates_are_merged_only_once(self):
        self.sync([])
        # Whatever creates such entries in the future, they must not disappear
        ids = [self.add_record(runner="wine"), self.add_record(runner="linux")]

        self.sync([])

        self.assertEqual(self.get_local_ids(), ids)

    def test_entries_that_are_not_plain_records_are_kept(self):
        """Anything the user installed or changed must survive, whatever else has the same slug"""
        for fields in (
            {"installed": 1, "configpath": "test-game-2"},
            {"installer_slug": "test-game-gog"},
            {"notes": "Level 5"},
            {"sortname": "Game, Test"},
            {"has_custom_banner": 1},
            {"name": "My Name"},
        ):
            with self.subTest(fields=fields):
                ids = [self.add_record(installed=1, configpath="test-game-1"), self.add_record(**fields)]

                self.sync([])

                self.assertEqual(self.get_local_ids(), ids)
                for game_id in ids:
                    games.delete_game(game_id)
                settings.write_setting(DUPLICATES_MERGED_SETTING, False)

    def test_same_game_from_two_stores_is_kept(self):
        steam_id = self.add_record(service="steam", service_id="1")
        gog_id = self.add_record(service="gog", service_id="2")
        self.add_record()

        self.sync([])

        self.assertEqual(self.get_local_ids(), [steam_id, gog_id])

    def test_record_without_a_store_id_is_merged_into_the_game_from_that_store(self):
        """The remote library doesn't always return the ID"""
        self.add_record(service="gog")
        gog_id = self.add_record(service="gog", service_id="2")
        other_id = self.add_record(service="gog", service_id="3")

        self.sync([])

        self.assertEqual(self.get_local_ids(), [gog_id, other_id])

    def test_record_from_a_store_is_kept_next_to_a_game_without_one(self):
        """Merging the record would lose the link to the store"""
        installed_id = self.add_record(installed=1, configpath="test-game-1")
        gog_id = self.add_record(service="gog", service_id="2", playtime=5.0)
        self.add_record(service="gog", service_id="2")

        self.sync([])

        self.assertEqual(self.get_local_ids(), [installed_id, gog_id])
        installed_game, gog_game = (games.get_game_by_field(game_id, "id") for game_id in (installed_id, gog_id))
        self.assertFalse(installed_game["service"])
        self.assertEqual((gog_game["service"], gog_game["service_id"]), ("gog", "2"))
