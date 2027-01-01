import json
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.services.ubisoft import UbisoftConnectService
from lutris.util.log import logger
from lutris.util.ubisoft.vdat import VdatError, VdatUnavailableError

LAUNCHER_DIR = "drive_c/users/steamuser/AppData/Local/Ubisoft Game Launcher"


def api_game(space_id, *platforms):
    groups = [[{"id": "1", "name": platform, "type": platform}] for platform in platforms]
    return {
        "spaceId": space_id,
        "name": space_id,
        "coverUrl": f"https://example.com/{space_id}.jpg",
        "viewer": {"meta": {"id": "1", "ownedPlatformGroups": groups}},
    }


def local_game(space_id, install_id):
    return {"spaceId": space_id, "launchId": install_id, "installId": install_id, "name": space_id, "thumbImage": ""}


class TestUbisoftLoad(TestCase):
    def load(self, api_games, local_games=(), owned_install_ids=None):
        """Load the library, and return the details of the games by appid"""
        service = UbisoftConnectService()
        response = {"data": {"viewer": {"ownedGames": {"nodes": api_games}}}}
        with (
            patch.object(service, "load_credentials", return_value={}),
            patch.object(service.client, "authorise_with_stored_credentials"),
            patch.object(service.client, "get_club_titles", return_value=response),
            patch.object(service, "get_configurations", return_value=b""),
            patch.object(service, "get_owned_install_ids", return_value=owned_install_ids),
            patch("lutris.services.ubisoft.UbisoftParser.parse_games", return_value=local_games),
            patch("lutris.services.ubisoft.UbisoftGame.save"),
        ):
            return {game.appid: json.loads(game.details) for game in service.load()}

    def test_skips_games_only_owned_on_consoles(self):
        games = self.load([api_game("pc", "PS4", "PC"), api_game("console", "PS4", "XONE"), api_game("unknown")])
        self.assertEqual(set(games), {"pc", "unknown"})

    def test_adds_only_owned_local_games(self):
        games = self.load([], [local_game("owned", "1"), local_game("not-owned", "2")], {"1"})
        self.assertEqual(set(games), {"owned"})

    def test_owned_edition_wins(self):
        editions = [local_game("game", "1"), local_game("game", "2"), local_game("game", "3")]
        for owned_id in ("1", "2", "3"):
            with self.subTest(owned_id=owned_id):
                games = self.load([api_game("game", "PC")], editions, {owned_id})
                self.assertEqual(games["game"]["installId"], owned_id)

    def test_adds_all_local_games_if_ownership_is_unknown(self):
        games = self.load([], [local_game("a", "1"), local_game("b", "2")])
        self.assertEqual(set(games), {"a", "b"})

    def test_local_game_keeps_cover_from_api(self):
        games = self.load([api_game("game", "PC")], [local_game("game", "7")], set())
        self.assertEqual(games["game"]["installId"], "7")
        self.assertEqual(games["game"]["coverUrl"], "https://example.com/game.jpg")

    def test_local_game_without_a_name_gets_it_from_api(self):
        unnamed = {**local_game("game", "1"), "name": ""}
        editions = [dict(unnamed), {**local_game("game", "2"), "name": "Other edition"}]
        games = self.load([api_game("game", "PC")], editions, {"1"})
        self.assertEqual((games["game"]["name"], games["game"]["installId"]), ("game", "1"))
        self.assertEqual(self.load([], [unnamed], {"1"}), {})


class TestUbisoftCacheFiles(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.launcher_dir = os.path.join(temp_dir.name, LAUNCHER_DIR)
        self.service = UbisoftConnectService()
        self.service.client.user_id = "me"
        patcher = patch("lutris.services.ubisoft.get_game_by_field", return_value={"directory": temp_dir.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, mtime):
        path = os.path.join(self.launcher_dir, "cache", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"plain")
        os.utime(path, (mtime, mtime))
        return path

    def test_reads_newest_configuration(self):
        self.write("configuration/configurations", 1)
        vdat_path = self.write("configuration/configurations.vdat", 2)
        with patch("lutris.services.ubisoft.read_vdat", return_value=b"decrypted") as read_vdat:
            self.assertEqual(self.service.get_configurations(), b"decrypted")
        read_vdat.assert_called_once_with(vdat_path, [("steamuser", self.launcher_dir)])

        self.write("configuration/configurations", 3)
        self.assertEqual(self.service.get_configurations(), b"plain")

    def test_unreadable_vdat_is_not_fatal(self):
        self.write("configuration/configurations.vdat", 1)
        self.write("ownership/me.vdat", 1)
        with patch("lutris.services.ubisoft.read_vdat", side_effect=VdatError("Damaged")):
            self.assertIsNone(self.service.get_configurations())
            self.assertIsNone(self.service.get_owned_install_ids())

    def test_older_configuration_is_used_if_newest_is_unreadable(self):
        self.write("configuration/configurations", 1)
        self.write("configuration/configurations.vdat", 2)
        with patch("lutris.services.ubisoft.read_vdat", side_effect=VdatError("Damaged")):
            self.assertEqual(self.service.get_configurations(), b"plain")

    def test_traceback_is_only_logged_for_unexpected_errors(self):
        self.write("configuration/configurations.vdat", 1)
        for error, level in ((VdatUnavailableError("Not installed"), "WARNING"), (VdatError("Damaged"), "ERROR")):
            with self.subTest(level=level), patch("lutris.services.ubisoft.read_vdat", side_effect=error):
                with self.assertLogs(logger, "WARNING") as logs:
                    self.assertIsNone(self.service.get_configurations())
                self.assertEqual([record.levelname for record in logs.records], [level])
                self.assertEqual(bool(logs.records[0].exc_info), level == "ERROR")

    def test_owned_install_ids_of_this_account(self):
        self.write("ownership/somebody.vdat", 1)
        self.assertIsNone(self.service.get_owned_install_ids())
        self.write("ownership/me.vdat", 1)
        # Two records with the IDs 300 and 5, and a field that isn't a record
        ownership = b"\x0a\x05\x08\xac\x02\x10\x01" + b"\x0a\x02\x08\x05" + b"\x12\x01x"
        with patch("lutris.services.ubisoft.read_vdat", return_value=ownership):
            self.assertEqual(self.service.get_owned_install_ids(), {"300", "5"})
