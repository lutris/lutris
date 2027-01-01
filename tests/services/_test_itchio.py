"""Tests for the itch.io service."""

import os
import tempfile
import unittest
from unittest.mock import patch

from lutris.services.itchio import ItchIoGame, ItchIoService

PAID_GAME = {"id": 1234, "title": "Paid Game", "traits": ["can_be_bought", "p_linux"], "min_price": 500}
DOWNLOAD_KEY_ID = 98765


class ItchIoServiceTestCase(unittest.TestCase):
    """Keep all itch.io caches in a temporary directory."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        cache_patch = patch.multiple(
            ItchIoService,
            cache_path=temp_dir.name,
            games_cache_path=os.path.join(temp_dir.name, "games/"),
            collection_cache_path=os.path.join(temp_dir.name, "collections/"),
            key_cache_file=os.path.join(temp_dir.name, "profile/owned-keys.json"),
            collection_list_cache_file=os.path.join(temp_dir.name, "profile/collections.json"),
        )
        cache_patch.start()
        self.addCleanup(cache_patch.stop)
        self.service = ItchIoService()


class TestGetKey(ItchIoServiceTestCase):
    """A game bought after the library was last loaded has no download key in the cache."""

    def test_newly_bought_game_finds_its_key(self):
        owned_keys = {"owned_keys": [{"id": DOWNLOAD_KEY_ID, "game": dict(PAID_GAME)}], "per_page": 50}
        with (
            patch.object(self.service, "fetch_game", return_value={"game": dict(PAID_GAME)}),
            patch.object(self.service, "fetch_owned_keys", return_value=owned_keys),
        ):
            # Lutris keeps itch.io IDs as strings; the API gives them as numbers
            self.assertEqual(self.service.get_key(str(PAID_GAME["id"])), DOWNLOAD_KEY_ID)


class TestLoad(ItchIoServiceTestCase):
    def load_slugs(self, *library):
        """Loads these (id, title) pairs, and returns the slugs of the games by appid."""
        with (
            patch.object(self.service, "is_connected", return_value=True),
            patch.object(self.service, "get_games", return_value=[{"id": i, "title": title} for i, title in library]),
            patch.object(ItchIoGame, "save", autospec=True) as save,
        ):
            games = self.service.load()
        self.assertEqual([call.args[0] for call in save.call_args_list], games)
        return [(game.appid, game.slug) for game in games]

    def test_games_with_the_same_title_get_their_own_slugs(self):
        self.assertEqual(
            self.load_slugs((100, "Escape"), (200, "Escape"), (300, "Other")),
            [("100", "escape-100"), ("200", "escape-200"), ("300", "other")],
        )

    def test_games_with_similar_titles_get_their_own_slugs(self):
        self.assertEqual(
            self.load_slugs((100, "Escape!"), (200, "ESCAPE")),
            [("100", "escape-100"), ("200", "escape-200")],
        )

    def test_game_that_is_also_in_a_collection_is_loaded_once(self):
        self.assertEqual(self.load_slugs((100, "Escape"), (100, "Escape")), [("100", "escape")])


class TestApiKey(unittest.TestCase):
    def test_saved_key_loses_surrounding_whitespace(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        key_path = os.path.join(temp_dir.name, "api-key")
        with open(key_path, "w", encoding="utf-8") as key_file:
            key_file.write(" abc123\n")
        with patch.object(ItchIoService, "api_key_path", key_path):
            self.assertEqual(ItchIoService().get_headers(), {"Authorization": "Bearer abc123"})


class TestPagination(ItchIoServiceTestCase):
    def test_collection_short_page_does_not_end_pagination(self):
        """A short page is not necessarily the last one."""
        # Page 1 has only 3 rows because two games were removed from the collection.
        pages = {
            1: [{"game": {"id": i, "title": f"Game {i}"}} for i in (8, 7, 6)],
            2: [{"game": {"id": i, "title": f"Game {i}"}} for i in (5, 4, 3, 2, 1)],
            3: {},
        }

        requested_pages = []

        def fetch_collection_games(collection_id, query):
            requested_pages.append(query["page"])
            self.assertEqual(collection_id, 1234)
            return {"collection_games": pages[query["page"]], "per_page": 5, "page": query["page"]}

        with patch.object(self.service, "fetch_collection_games", side_effect=fetch_collection_games):
            games = self.service.get_games_in_collections([{"id": 1234, "title": "Lutris"}], force_load=True)

        self.assertEqual([game["id"] for game in games], [8, 7, 6, 5, 4, 3, 2, 1])
        self.assertEqual(requested_pages, [1, 2, 3])

    def test_owned_keys_short_page_does_not_end_pagination(self):
        pages = {
            1: [{"id": 1, "game": {"id": 100, "title": "First"}}],
            2: [{"id": 2, "game": {"id": 200, "title": "Second"}}],
            3: {},
        }

        requested_pages = []

        def fetch_owned_keys(query):
            requested_pages.append(query["page"])
            return {"owned_keys": pages[query["page"]], "per_page": 2, "page": query["page"]}

        with patch.object(self.service, "fetch_owned_keys", side_effect=fetch_owned_keys):
            games = self.service.get_owned_games(force_load=True)

        self.assertEqual([game["id"] for game in games], [100, 200])
        self.assertEqual(requested_pages, [1, 2, 3])

    def test_malformed_pages_are_not_treated_as_end(self):
        """A malformed response must fail without being cached."""
        bad_responses = (
            {"page": 1, "per_page": 2},  # e.g. an empty HTTP body: no owned_keys field
            {"owned_keys": {"errors": ["oops"]}, "page": 1, "per_page": 2},
            [],  # not a JSON object at all
        )
        for bad_response in bad_responses:
            with self.subTest(response=bad_response):
                with (
                    patch.object(self.service, "fetch_owned_keys", return_value=bad_response) as fetch_owned_keys,
                    self.assertRaisesRegex(ValueError, "owned_keys"),
                ):
                    self.service.get_owned_games(force_load=True)
                self.assertEqual(fetch_owned_keys.call_count, 1)
                self.assertFalse(os.path.exists(ItchIoService.key_cache_file))
