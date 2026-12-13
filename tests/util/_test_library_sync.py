from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris import settings
from lutris.database import games, schema
from lutris.util.library_sync import LibrarySyncer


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
        for patcher in (
            patch.object(settings, "read_setting", return_value=None),
            patch.object(settings, "write_setting"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def sync(self, remote_library):
        request = MagicMock()
        request.json = remote_library
        with patch.object(LibrarySyncer, "_get_request", return_value=request):
            LibrarySyncer().sync_local_library()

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
