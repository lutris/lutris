import io
import json
import os
import tempfile
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from lutris.util import savesync


class FakeClient:
    """A WebDAV client that needs the folder of a file to exist, like a server does"""

    def __init__(self):
        self.folders = set()
        self.files = {}

    def exists(self, path):
        return path in self.folders

    def mkdir(self, path):
        self.folders.add(path)

    def upload_file(self, source, destination):
        if os.path.dirname(destination) not in self.folders:
            raise FileNotFoundError(destination)
        self.files[destination] = source


class TestSaveSync(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.game_dir = os.path.join(temp_dir.name, "game")
        self.remote_info_path = os.path.join(temp_dir.name, "host-1700000000.json")
        self.save_config = {"saves": "saves"}
        self.game = SimpleNamespace(
            slug="game",
            runner_name="linux",
            directory=self.game_dir,
            config=SimpleNamespace(game_level={"game": {"save_config": self.save_config}}, game_config={}),
        )

    def write_file(self, path):
        path = os.path.join(self.game_dir, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as save_file:
            save_file.write("save")

    def upload(self):
        with open(self.remote_info_path, "w", encoding="utf-8") as info_file:
            json.dump(savesync.SaveInfo(self.game).get_save_files(), info_file)

    def check(self):
        output = io.StringIO()
        with (
            patch("lutris.util.savesync.settings.read_setting", return_value="lutris"),
            patch("lutris.util.savesync.get_webdav_client"),
            patch("lutris.util.savesync.get_existing_saves", return_value=[self.remote_info_path]),
            redirect_stdout(output),
        ):
            savesync.save_check(self.game)
        return output.getvalue()

    def test_same_files_are_synced(self):
        self.write_file("saves/slot1.sav")
        self.upload()
        self.assertIn("synced with local game", self.check())

    def test_file_that_was_not_uploaded(self):
        self.write_file("saves/slot1.sav")
        self.upload()
        self.write_file("saves/slot2.sav")
        output = self.check()
        self.assertIn("out of sync with local game", output)
        self.assertIn("'unsynced': ['slot2.sav'], 'newer': [], 'older': [], 'missing': []", output)

    def test_section_that_was_not_uploaded(self):
        self.write_file("saves/slot1.sav")
        self.upload()
        self.save_config["logs"] = "logs"
        self.write_file("logs/game.log")
        output = self.check()
        self.assertIn("out of sync with local game", output)
        self.assertIn("'unsynced': ['game.log']", output)

    def test_changed_config_is_out_of_sync(self):
        self.save_config["configs"] = "settings.ini"
        self.write_file("saves/slot1.sav")
        self.write_file("settings.ini")
        self.upload()
        os.utime(os.path.join(self.game_dir, "settings.ini"), (2000000000, 2000000000))
        output = self.check()
        self.assertIn("out of sync with local game", output)
        self.assertIn("'configs': {'unsynced': [], 'newer': ['settings.ini']", output)

    def upload_to_client(self):
        """Run the actual upload and return the uploaded files by destination"""
        client = FakeClient()
        with (
            patch("lutris.util.savesync.settings.read_setting", return_value="lutris"),
            patch("lutris.util.savesync.settings.CACHE_DIR", os.path.dirname(self.game_dir)),
            patch("lutris.util.savesync.get_webdav_client", return_value=client),
            patch("lutris.util.savesync.DIR_CREATE_CACHE", []),
            redirect_stdout(io.StringIO()),
        ):
            savesync.upload_save(self.game)
        # Destinations are lutris/game/<host>-<timestamp>/<file>
        return {destination.split("/", 3)[3]: source for destination, source in client.files.items()}

    def test_configs_are_uploaded(self):
        self.save_config.update({"configs": "settings.ini", "logs": "logs"})
        for path in ("saves/slot1.sav", "settings.ini", "logs/game.log"):
            self.write_file(path)
        uploads = self.upload_to_client()
        self.assertEqual({"saveinfo.json", "saves/slot1.sav", "settings.ini"}, set(uploads))
        self.assertEqual(os.path.join(self.game_dir, "settings.ini"), uploads["settings.ini"])

    def test_subfolders_are_uploaded(self):
        self.write_file("saves/slot1.sav")
        self.write_file("saves/profile/world/slot2.sav")
        uploads = self.upload_to_client()
        self.assertEqual({"saveinfo.json", "saves/slot1.sav", "saves/profile/world/slot2.sav"}, set(uploads))

    def test_upload_without_saves(self):
        self.save_config.clear()
        self.save_config["configs"] = "config"
        self.write_file("config/settings.ini")
        self.assertEqual({"saveinfo.json", "config/settings.ini"}, set(self.upload_to_client()))
