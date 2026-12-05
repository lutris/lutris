import io
from email.message import Message
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import URLError

from lutris.migrations import retrieve_discord_appids
from lutris.util import http


class TestDiscordMigration(TestCase):
    @patch.object(http, "DEFAULT_TIMEOUT", 30)
    @patch.object(retrieve_discord_appids.sql, "db_update")
    @patch.object(retrieve_discord_appids, "get_games_where", return_value=[{"slug": "example"}])
    @patch.object(http, "get_opener", return_value=None)
    @patch("urllib.request.urlopen", side_effect=URLError(TimeoutError("timed out")))
    def test_unresponsive_api_uses_short_timeout_and_skips_update(self, urlopen, _get_opener, _get_games, db_update):
        with self.assertLogs("lutris.util.log", level="ERROR"):
            retrieve_discord_appids.migrate()

        urlopen.assert_called_once()
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 15)
        db_update.assert_not_called()

    @patch.object(http, "DEFAULT_TIMEOUT", 7)
    @patch.object(retrieve_discord_appids, "get_games_where", return_value=[{"slug": "example"}])
    @patch.object(http, "get_opener", return_value=None)
    @patch("urllib.request.urlopen", side_effect=URLError(TimeoutError("timed out")))
    def test_migration_preserves_a_shorter_configured_timeout(self, urlopen, _get_opener, _get_games):
        with self.assertLogs("lutris.util.log", level="ERROR"):
            retrieve_discord_appids.migrate()

        urlopen.assert_called_once()
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 7)

    @patch.object(http, "DEFAULT_TIMEOUT", 30)
    @patch.object(retrieve_discord_appids.sql, "db_update")
    @patch.object(retrieve_discord_appids, "get_games_where", return_value=[{"slug": "example"}])
    @patch.object(http, "get_opener", return_value=None)
    @patch("urllib.request.urlopen")
    def test_pagination_uses_short_timeout_and_updates_metadata(self, urlopen, _get_opener, _get_games, db_update):
        responses = [
            b'{"results": [], "next": "https://lutris.net/api/games?page=2"}',
            b'{"results": [{"slug": "example", "name": "Example", "discord_id": "1234"}]}',
        ]
        urlopen.side_effect = [
            Mock(
                getheaders=Mock(return_value=[]),
                info=Mock(return_value=Message()),
                getcode=Mock(return_value=200),
                read=io.BytesIO(response).read,
            )
            for response in responses
        ]

        retrieve_discord_appids.migrate()

        self.assertEqual(urlopen.call_count, 2)
        for call in urlopen.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 15)
        db_update.assert_called_once_with(
            retrieve_discord_appids.settings.DB_PATH, "games", {"discord_id": "1234"}, {"slug": "example"}
        )
