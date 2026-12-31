from unittest import TestCase
from unittest.mock import patch

from lutris.util.ubisoft.parser import UbisoftParser


class TestUbisoftParser(TestCase):
    def setUp(self):
        self.parser = UbisoftParser()

    def test_get_field_from_yaml_with_null_name(self):
        game_yaml = {"root": {"name": None, "installer": {"game_identifier": "Some Game"}}}
        self.assertEqual(self.parser._get_field_from_yaml(game_yaml, "name"), "Some Game")

    def test_get_field_from_yaml_with_missing_thumb_image(self):
        game_yaml = {"root": {"name": "Some Game"}}
        self.assertEqual(self.parser._get_field_from_yaml(game_yaml, "thumb_image"), "")

    def test_unreadable_game_does_not_hide_the_others(self):
        games = [
            "root:\n  start_game: {}\n  name: First\n",
            "root: [start_game\n",  # invalid YAML
            "start_game: {}\n",  # no root
            "root:\n  start_game: {}\n  name: Last\n",
        ]
        records, raw = [], b""
        for install_id, game in enumerate(games):
            content = game.encode()
            records.append({"offset": len(raw), "size": len(content), "install_id": install_id, "launch_id": 0})
            raw += content
        with patch.object(self.parser, "_iter_configuration_items", return_value=records):
            self.assertEqual([game["name"] for game in self.parser.parse_games(raw)], ["First", "Last"])
