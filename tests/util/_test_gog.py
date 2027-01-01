import json
import os
import tempfile
import zlib
from unittest import TestCase
from unittest.mock import patch

from lutris.util import gog
from lutris.util.http import HTTPError


class TestGetGogGamePath(TestCase):
    def test_returns_none_when_gog_games_folder_is_missing(self):
        with tempfile.TemporaryDirectory() as target_path:
            self.assertIsNone(gog.get_gog_game_path(target_path))

    def test_returns_none_when_gog_games_folder_is_empty(self):
        with tempfile.TemporaryDirectory() as target_path:
            os.makedirs(os.path.join(target_path, "drive_c", "GOG Games"))

            self.assertIsNone(gog.get_gog_game_path(target_path))

    def test_returns_the_installed_game_path(self):
        with tempfile.TemporaryDirectory() as target_path:
            game_path = os.path.join(target_path, "drive_c", "GOG Games", "Some Game")
            os.makedirs(game_path)

            self.assertEqual(gog.get_gog_game_path(target_path), game_path)


class TestUsesGogScummvm(TestCase):
    """GOG's build manifests say which games come with GOG's ScummVM."""

    BUILDS_URL = "https://content-system.gog.com/products/1/os/windows/builds?generation=2"
    MANIFEST_URL = "https://cdn.example/manifest"

    def check(self, generation, manifest):
        responses = {
            self.BUILDS_URL: {"items": [{"generation": generation, "link": self.MANIFEST_URL}]},
            self.MANIFEST_URL: manifest,
        }

        class FakeRequest:
            def __init__(self, url, timeout=None):
                self.url = url

            def get(self):
                response = responses[self.url]
                if isinstance(response, Exception):
                    raise response
                self.json = response
                self.content = response if isinstance(response, bytes) else json.dumps(response).encode()
                return self

        with patch.object(gog, "Request", FakeRequest):
            return gog.uses_gog_scummvm("1")

    def test_second_generation_dependency(self):
        manifest = zlib.compress(json.dumps({"dependencies": ["DirectX", "ScummVM"]}).encode())
        self.assertTrue(self.check(2, manifest))

    def test_second_generation_without_scummvm(self):
        self.assertFalse(self.check(2, zlib.compress(json.dumps({"dependencies": None}).encode())))

    def test_first_generation_redistributable(self):
        manifest = {"product": {"depots": [{"languages": ["English"]}, {"redist": "ScummVM", "targetDir": "scummvm"}]}}
        self.assertTrue(self.check(1, manifest))

    def test_failure_means_no(self):
        with self.assertLogs("lutris.util.log", "ERROR"):
            self.assertFalse(self.check(2, HTTPError("Unable to connect")))
