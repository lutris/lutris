"""Tests for Steam shortcut generation."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from lutris import settings
from lutris.util import resources
from lutris.util.steam import config as steam_config
from lutris.util.steam import shortcut


class Game:
    id = "game-1"
    slug = "game"
    name = "Game"
    runner_name = "wine"


class TestSteamShortcut(unittest.TestCase):
    @patch.object(shortcut, "is_flatpak_lutris", return_value=True)
    @patch.object(resources, "get_icon_path", return_value="icon")
    def test_flatpak_shortcut_uses_utf8_locale(self, _get_icon_path, _is_flatpak):
        generated = shortcut.generate_shortcut(Game(), "default")

        self.assertEqual(
            generated["LaunchOptions"],
            "LC_ALL=C.UTF-8 %command% run net.lutris.Lutris lutris:rungameid/game-1/default",
        )
        # The Exe must stay put; Steam derives the non-Steam AppID from it.
        self.assertEqual(generated["Exe"], '"/usr/bin/flatpak"')

    @patch.object(shortcut, "is_flatpak_lutris", return_value=False)
    @patch.object(resources, "get_icon_path", return_value="icon")
    def test_non_flatpak_shortcut_is_unprefixed(self, _get_icon_path, _is_flatpak):
        generated = shortcut.generate_shortcut(Game(), "default")

        self.assertEqual(generated["LaunchOptions"], "lutris:rungameid/game-1/default")
        self.assertEqual(generated["Exe"], '"lutris"')


class TestSteamShortcutArtwork(unittest.TestCase):
    SUFFIXES = ("", "p", "_hero", "_icon")

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.grid = root / "grid"
        self.grid.mkdir()
        source = root / "default.jpg"
        source.write_bytes(b"default artwork")
        self.game = Game()
        self.appid = shortcut.generate_appid(self.game)
        stack.enter_context(patch.object(shortcut, "get_config_path", return_value=str(root)))
        stack.enter_context(patch.object(shortcut, "is_flatpak_lutris", return_value=False))
        for getter in ("get_cover_path", "get_banner_path", "get_icon_path"):
            stack.enter_context(patch.object(resources, getter, return_value=str(source)))

    def contents(self):
        return {path.name: path.read_bytes() for path in self.grid.iterdir()}

    def test_creating_shortcut_preserves_existing_artwork_in_supported_formats(self):
        for extension in (".jpg", ".png", ".webp"):
            for suffix in self.SUFFIXES:
                with self.subTest(extension=extension, suffix=suffix):
                    for path in self.grid.iterdir():
                        path.unlink()
                    custom = f"{self.appid}{suffix}{extension}"
                    (self.grid / custom).write_bytes(b"custom artwork")
                    # Another game's artwork and unrelated assets must not affect this one.
                    (self.grid / f"{self.appid}_logo.png").write_bytes(b"logo")
                    (self.grid / "1.png").write_bytes(b"other game")

                    shortcut.create_shortcut(self.game, "default")

                    expected = {
                        f"{self.appid}{other}.jpg": b"default artwork" for other in self.SUFFIXES if other != suffix
                    }
                    expected.update(
                        {
                            custom: b"custom artwork",
                            f"{self.appid}_logo.png": b"logo",
                            "1.png": b"other game",
                        }
                    )
                    self.assertEqual(self.contents(), expected)
                    shortcut.remove_shortcut(self.game)

    def test_missing_and_empty_artwork_gets_default_images(self):
        shortcut.set_artwork(self.game)
        expected = {f"{self.appid}{suffix}.jpg": b"default artwork" for suffix in self.SUFFIXES}
        self.assertEqual(self.contents(), expected)

        for path in self.grid.iterdir():
            path.unlink()
        (self.grid / f"{self.appid}.jpg").touch()
        (self.grid / f"{self.appid}p.png").touch()
        shortcut.set_artwork(self.game)
        expected[f"{self.appid}p.png"] = b""
        self.assertEqual(self.contents(), expected)


class TestSteamUsers(unittest.TestCase):
    """Picking which Steam account is the active one"""

    ACCOUNTS = {
        "users": {
            "76561197960287930": {"AccountName": "older", "Timestamp": "1700000000"},
            "76561197960287931": {"AccountName": "newer", "Timestamp": "1800000000"},
        }
    }

    def get_users(self, config):
        with patch.object(steam_config, "read_user_config", return_value=config):
            return steam_config.get_steam_users()

    def test_most_recent_flag_wins_when_steam_writes_it(self):
        config = {"users": dict(self.ACCOUNTS["users"])}
        config["users"]["76561197960287930"] = dict(config["users"]["76561197960287930"], MostRecent="1")
        self.assertEqual(self.get_users(config)[0]["AccountName"], "older")

    def test_falls_back_to_the_login_timestamp(self):
        """Current Steam no longer writes MostRecent, which left file order deciding."""
        self.assertEqual(self.get_users(self.ACCOUNTS)[0]["AccountName"], "newer")

    def test_accounts_without_a_timestamp_sort_last(self):
        config = {"users": dict(self.ACCOUNTS["users"], **{"76561197960287932": {"AccountName": "undated"}})}
        self.assertEqual(self.get_users(config)[-1]["AccountName"], "undated")

    def test_a_missing_optional_key_is_not_logged(self):
        with self.assertNoLogs("lutris.util.log", level="WARNING"):
            self.get_users(self.ACCOUNTS)

    def test_a_missing_key_still_warns_by_default(self):
        with self.assertLogs("lutris.util.log", level="WARNING"):
            steam_config.get_config_value({"AccountName": "x"}, "nope")


class _FakeResponse:
    status_code = 200

    def __init__(self, json_data):
        self.json_data = json_data

    def json(self):
        return self.json_data


class TestSteamLibrary(unittest.TestCase):
    """Fetching the games owned by a Steam account"""

    @patch.object(settings, "STEAM_API_KEY", "SECRETKEY")
    def test_empty_response_does_not_log_the_api_key(self):
        with patch.object(steam_config.requests, "get", return_value=_FakeResponse({"response": {}})):
            with self.assertLogs("lutris.util.log", level="INFO") as logs:
                games = steam_config.get_steam_library("76561197960287930")

        self.assertEqual(games, [])
        self.assertIn("76561197960287930", "\n".join(logs.output))
        self.assertNotIn("SECRETKEY", "\n".join(logs.output))
