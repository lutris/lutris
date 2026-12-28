import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris.services import scummvm
from lutris.services.scummvm import ScummvmGame, ScummvmService

GAME = """
[monkey]
description=The Secret of Monkey Island (CD/DOS/English)
path=/games/monkey
engineid=scumm
gameid=monkey
"""


class TestScummvmService(TestCase):
    def load_games(self, config):
        """Return the games that are found in the content of a ScummVM config file"""
        games = []
        with TemporaryDirectory() as directory:
            config_file = Path(directory) / "scummvm.ini"
            config_file.write_text(config, encoding="utf-8")
            with (
                patch.object(scummvm, "SCUMMVM_CONFIG_FILE", str(config_file)),
                patch.object(ScummvmGame, "save", autospec=True, side_effect=games.append),
            ):
                ScummvmService().load()
        return games

    def test_sections_without_a_game_are_skipped(self):
        settings = (
            "[scummvm]\nversioninfo=2.9.1\n"
            "\n[keymapper]\nkeymap_global_MENU=C+F5 JOY_START\n"
            "\n[cloud]\ncurrent_storage_id=0\n"
        )
        games = self.load_games(settings + GAME)

        self.assertEqual([game.appid for game in games], ["monkey"])
        self.assertEqual(games[0].name, "The Secret of Monkey Island (CD/DOS/English)")
        self.assertEqual(games[0].slug, "the-secret-of-monkey-island")

    def test_percent_signs_are_kept(self):
        games = self.load_games(GAME.replace("/games/monkey", "/games/100% adventures/monkey"))

        self.assertEqual(json.loads(games[0].details), {"path": "/games/100% adventures/monkey"})
