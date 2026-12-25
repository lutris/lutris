import io
import json
import os
import tempfile
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from lutris.util import savesync


class TestSaveCheck(TestCase):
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
