import json
import sqlite3
import tempfile
import urllib.error
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris import settings
from lutris.database import games as games_db
from lutris.migrations import retrieve_discord_appids
from lutris.util import http


class RetrieveDiscordAppIdsTest(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        db_path = str(Path(temp_dir.name) / "test.db")
        with sqlite3.connect(db_path) as db:
            db.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, slug TEXT, name TEXT, discord_id TEXT)")
            db.executemany(
                "INSERT INTO games (slug, name, discord_id) VALUES (?, ?, ?)",
                [("missing", "Missing", None), ("other", "Other", "existing")],
            )
        db.close()
        for patcher in (
            patch.object(settings, "DB_PATH", db_path),
            patch.object(http, "get_opener", return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def discord_id(self, slug):
        return games_db.get_games_where(slug=slug)[0]["discord_id"]

    def response(self, content):
        response = MagicMock()
        response.__enter__.return_value = response
        response.getheaders.return_value = []
        response.getcode.return_value = 200
        response.info.return_value = {}
        response.read.side_effect = [content, b""]
        return response

    def test_unauthorized_response_does_not_abort_migration(self):
        error = urllib.error.HTTPError("https://example.invalid/api/games", 401, "Unauthorized", {}, None)
        with patch.object(http.urllib.request, "urlopen", side_effect=error):
            retrieve_discord_appids.migrate()
        self.assertIsNone(self.discord_id("missing"))
        self.assertEqual(self.discord_id("other"), "existing")

    def test_malformed_json_does_not_abort_migration(self):
        with patch.object(http.urllib.request, "urlopen", return_value=self.response(b"<not JSON>")):
            retrieve_discord_appids.migrate()
        self.assertIsNone(self.discord_id("missing"))
        self.assertEqual(self.discord_id("other"), "existing")

    def test_server_failure_does_not_abort_migration(self):
        error = urllib.error.HTTPError("https://example.invalid/api/games", 503, "Unavailable", {}, None)
        with patch.object(http.urllib.request, "urlopen", side_effect=error):
            retrieve_discord_appids.migrate()
        self.assertIsNone(self.discord_id("missing"))
        self.assertEqual(self.discord_id("other"), "existing")

    def test_valid_response_updates_missing_id(self):
        data = {"results": [{"slug": "missing", "name": "Missing", "discord_id": "new-id"}]}
        with patch.object(
            http.urllib.request, "urlopen", return_value=self.response(json.dumps(data).encode())
        ) as open_url:
            retrieve_discord_appids.migrate()
        self.assertEqual(self.discord_id("missing"), "new-id")
        self.assertEqual(self.discord_id("other"), "existing")
        self.assertEqual(json.loads(open_url.call_args.args[0].data)["games"], ["missing"])

    def test_no_missing_ids_does_not_contact_api(self):
        with sqlite3.connect(settings.DB_PATH) as db:
            db.execute("UPDATE games SET discord_id = 'already-set' WHERE discord_id IS NULL")
        db.close()
        with patch.object(http.urllib.request, "urlopen") as open_url:
            retrieve_discord_appids.migrate()
        open_url.assert_not_called()
