"""Tests for Steam shortcut generation."""

import os
import shlex
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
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


class TestFlatpakSteamShortcut(unittest.TestCase):
    """Neither Lutris nor Flatpak can be run inside the sandbox of Steam"""

    def setUp(self):
        for target, name, value in (
            (shortcut, "is_flatpak_steam", True),
            (resources, "get_icon_path", "icon"),
            (shortcut.Path, "home", Path("/home/me")),
        ):
            patcher = patch.object(target, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @patch.object(shortcut, "is_flatpak_lutris", return_value=True)
    def test_flatpak_lutris(self, _is_flatpak):
        generated = shortcut.generate_shortcut(Game(), None)
        self.assertEqual(generated["Exe"], '"/usr/bin/flatpak-spawn"')
        arguments = shlex.split(generated["LaunchOptions"])
        self.assertEqual(arguments[:5], ["--host", "--watch-bus", "--env=LC_ALL=C.UTF-8", "sh", "-c"])
        self.assertEqual(arguments[-1], "lutris:rungameid/game-1")

    @patch.object(shortcut, "is_flatpak_lutris", return_value=True)
    def test_flatpak_lutris_receives_the_stop_signal(self, _is_flatpak):
        """Run the actual command, with a fake 'flatpak' that saves its arguments and the signal"""
        with TemporaryDirectory() as directory:
            log = Path(directory, "log")
            fake_flatpak = Path(directory, "flatpak")
            fake_flatpak.write_text(
                f"#!/bin/sh\ntrap 'echo stopped >> {log}; exit' TERM\necho \"$@\" >> {log}\n"
                "while :; do sleep 0.01; done\n"
            )
            fake_flatpak.chmod(0o755)
            launch_options = shortcut.generate_shortcut(Game(), "my config")["LaunchOptions"]
            command = shlex.split(launch_options)[3:]
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"])
            with subprocess.Popen(command, env=env, start_new_session=True) as process:
                self.wait_for(log, 1)
                process.terminate()  # only the outer process, like Steam
                process.wait(timeout=10)
                self.wait_for(log, 2)
            self.assertEqual(
                log.read_text().splitlines(),
                ["run net.lutris.Lutris lutris:rungameid/game-1/my%20config", "stopped"],
            )

    def wait_for(self, log, num_lines):
        deadline = time.monotonic() + 10
        while not log.exists() or len(log.read_text().splitlines()) < num_lines:
            self.assertLess(time.monotonic(), deadline, "Timed out")
            time.sleep(0.01)

    @patch.object(shortcut, "is_flatpak_lutris", return_value=False)
    def test_native_lutris(self, _is_flatpak):
        generated = shortcut.generate_shortcut(Game(), None)
        self.assertEqual(generated["Exe"], '"/usr/bin/flatpak-spawn"')
        self.assertEqual(generated["LaunchOptions"], "--host --watch-bus lutris lutris:rungameid/game-1")

    def test_standalone_script(self):
        generated = shortcut.generate_standalone_shortcut(Game(), None)
        self.assertEqual(generated["Exe"], '"/usr/bin/flatpak-spawn"')
        self.assertEqual(
            shlex.split(generated["LaunchOptions"])[:3],
            ["--host", "--watch-bus", "/home/me/.local/share/applications/lutris-game.sh"],
        )
        self.assertEqual(generated["StartDir"], '"/home/me"')

    def test_shortcuts_are_still_recognized(self):
        game = Game()
        game.id = "12"
        for generate in (shortcut.generate_shortcut, shortcut.generate_standalone_shortcut):
            self.assertTrue(shortcut.matches_id(generate(game, None), game))


class TestFlatpakSteamDetection(unittest.TestCase):
    def test_depends_on_where_the_shortcuts_are(self):
        with TemporaryDirectory() as home, patch.dict("os.environ", {"HOME": home}):
            app_path = Path(home, ".var/app/com.valvesoftware.Steam")
            app_path.mkdir(parents=True)
            Path(home, ".steam").symlink_to(app_path)
            for config_path, expected in (
                (str(app_path / ".local/share/Steam/userdata/1/config"), True),
                (os.path.join(home, ".steam/data/Steam/userdata/1/config"), True),  # links to the Flatpak
                (os.path.join(home, ".local/share/Steam/userdata/1/config"), False),
                ("", False),
            ):
                with self.subTest(config_path), patch.object(shortcut, "get_config_path", return_value=config_path):
                    self.assertIs(shortcut.is_flatpak_steam(), expected)

    def test_permission_is_only_requested_if_it_is_missing(self):
        for is_flatpak, allowed, expected in (
            (True, False, True),
            (True, True, False),
            (True, None, False),
            (False, False, False),
        ):
            with (
                self.subTest(is_flatpak=is_flatpak, allowed=allowed),
                patch.object(shortcut, "is_flatpak_steam", return_value=is_flatpak),
                patch.object(shortcut, "is_flatpak_lutris", return_value=False),
                patch.object(shortcut.flatpak, "can_run_host_commands", return_value=allowed),
            ):
                self.assertIs(bool(shortcut.get_missing_permission_commands()), expected)

    def test_flatpak_lutris_without_write_access(self):
        with TemporaryDirectory() as home, patch.dict("os.environ", {"HOME": home}):
            userdata_path = Path(home, ".var/app/com.valvesoftware.Steam/.local/share/Steam/userdata")
            config_path = userdata_path / "123/config"
            config_path.mkdir(parents=True)
            with (
                patch.object(shortcut, "is_flatpak_lutris", return_value=True),
                patch.object(shortcut, "get_config_path", return_value=str(config_path)),
                patch.object(shortcut, "get_user_data_dirs", return_value=(str(userdata_path), ["123"])),
                patch.object(shortcut.flatpak, "can_run_host_commands", return_value=True),
            ):
                self.assertEqual(shortcut.get_missing_permission_commands(), [])
                with patch.object(shortcut.os, "access", return_value=False):
                    self.assertEqual(
                        shortcut.get_missing_permission_commands(),
                        [f"flatpak override --user --filesystem={userdata_path} net.lutris.Lutris"],
                    )
                    shortcut.create_shortcut(Game())
                    self.assertEqual(list(config_path.iterdir()), [])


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
