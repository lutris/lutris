from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris.services.flathub import FlathubGame, FlathubService


def get_response(url, params=None, timeout=None):
    """Answer like the Flathub API, which has two games per page here"""
    app_ids = ["org.example.First", "org.example.Second", "org.example.Third"]
    page = (params or {}).get("page", 1)
    hits = [{"app_id": app_id, "name": app_id.split(".")[-1]} for app_id in app_ids[page * 2 - 2 : page * 2]]
    return MagicMock(json=lambda: {"hits": hits, "page": page, "totalPages": 2, "totalHits": len(app_ids)})


class TestFlathubService(TestCase):
    @patch.object(FlathubGame, "save")
    @patch("lutris.services.flathub.requests.get", side_effect=get_response)
    def test_games_of_all_pages_are_loaded(self, mock_get, mock_save):
        games = FlathubService().load()

        self.assertEqual([game.name for game in games], ["First", "Second", "Third"])
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_save.call_count, 3)
