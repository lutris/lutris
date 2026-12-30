import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris.services.dolphin import DolphinBanner, DolphinGame, DolphinService
from lutris.util.dolphin import cache_reader


def pack_string(text):
    data = text.encode()
    return struct.pack("<I", len(data)) + data


def pack_game(version, name, game_id, platform):
    """Return a game in the format of GameFile::DoState() in Dolphin"""
    names = struct.pack("<II", 1, 1) + pack_string(name)
    data = b"\x01" + pack_string(f"/games/{name}.iso") + pack_string(f"{name}.iso")
    data += struct.pack("<QQI??", 1459978240, 1459978240, 0, False, False)
    data += names * 5  # Short and long names and makers, descriptions
    data += pack_string(name) + pack_string(game_id) + pack_string(game_id)
    if version == 26:
        data += pack_string("SBGG")  # triforce_id
    data += struct.pack("<Q", 0) + pack_string("01")
    data += struct.pack("<IIIIQ", 1, 1, platform, 0, 0) + pack_string("")
    data += struct.pack("<HB", 0, 0)
    if version >= 25:
        data += b"\x00"  # is_two_disc_game
    data += pack_string("2001/01/01") + pack_string("") * 3
    data += struct.pack("<I", 2) + b"\x10\x20\x30\x00" * 2 + struct.pack("<II", 2, 1)  # Volume banner
    data += struct.pack("<III", 0, 0, 0)  # Custom banner
    data += struct.pack("<I", 3) + b"png"  # Default cover
    data += struct.pack("<I", 0)  # Custom cover
    return data


class TestDolphinService(TestCase):
    def load_games(self, version, platforms):
        """Return the games found in a cache that has a game for each of the platform numbers"""
        content = b"".join(pack_game(version, f"Game {i}", f"GAM{i}01", number) for i, number in enumerate(platforms))
        header = struct.pack("<I4xQI", version, 20 + len(content), len(platforms))
        with TemporaryDirectory() as directory:
            cache_file = Path(directory) / "gamelist.cache"
            cache_file.write_bytes(header + content)
            with (
                patch.object(cache_reader, "DOLPHIN_GAME_CACHE_FILE", str(cache_file)),
                patch("lutris.services.dolphin.DOLPHIN_GAME_CACHE_FILE", str(cache_file)),
                patch.object(DolphinBanner, "dest_path", directory),
                patch.object(DolphinGame, "save"),
            ):
                return DolphinService().load()

    def check_games(self, version, platforms, expected_platforms):
        games = self.load_games(version, platforms)

        self.assertEqual([game.name for game in games], [f"Game {i}" for i in range(len(platforms))])
        self.assertEqual([game.appid for game in games], [f"GAM{i}01" for i in range(len(platforms))])
        details = [json.loads(game.details) for game in games]
        self.assertEqual([detail["path"] for detail in details], [f"/games/Game {i}.iso" for i in range(len(games))])
        self.assertEqual([detail["platform"] for detail in details], expected_platforms)

    def test_cache_without_two_disc_games(self):
        # GameCube disc, Wii disc, Wii WAD, ELF or DOL
        self.check_games(24, [0, 1, 2, 3], ["0", "1", "1", "0"])

    def test_cache_with_two_disc_games(self):
        self.check_games(25, [0, 1, 2, 3], ["0", "1", "1", "0"])

    def test_cache_with_triforce_games(self):
        # GameCube disc, Triforce, Wii disc, Wii WAD, ELF or DOL
        for version in (26, 27):
            with self.subTest(version=version):
                self.check_games(version, [0, 1, 2, 3, 4], ["0", "0", "1", "1", "0"])
