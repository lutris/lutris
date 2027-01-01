from unittest import TestCase

from lutris.util.ubisoft.parser import UbisoftParser


def make_varint(value):
    encoded = b""
    while value > 0x7F:
        encoded += bytes([value & 0x7F | 0x80])
        value >>= 7
    return encoded + bytes([value])


def make_field(number, value):
    """Encode a protobuf field"""
    if isinstance(value, int):
        return make_varint(number << 3) + make_varint(value)
    return make_varint(number << 3 | 2) + make_varint(len(value)) + value


def make_record(install_id, launch_id, content):
    return make_field(1, make_field(1, install_id) + make_field(2, launch_id) + make_field(3, content))


def make_game(install_id, size, name):
    """Make a record whose YAML is exactly this long"""
    content = f"root:\n  start_game: {{}}\n  name: {name}\n#".encode()
    return make_record(install_id, install_id, content.ljust(size, b"x"))


class TestUbisoftParser(TestCase):
    def setUp(self):
        self.parser = UbisoftParser()

    def test_get_field_from_yaml_with_null_name(self):
        game_yaml = {"root": {"name": None, "installer": {"game_identifier": "Some Game"}}}
        self.assertEqual(self.parser._get_field_from_yaml(game_yaml, "name"), "Some Game")

    def test_get_field_from_yaml_with_missing_thumb_image(self):
        game_yaml = {"root": {"name": "Some Game"}}
        self.assertEqual(self.parser._get_field_from_yaml(game_yaml, "thumb_image"), "")

    def parse(self, *records):
        return [
            (game["installId"], game["launchId"], game["name"]) for game in self.parser.parse_games(b"".join(records))
        ]

    def test_unreadable_game_does_not_hide_the_others(self):
        games = self.parse(
            make_record(1, 1, b"root:\n  start_game: {}\n  name: First\n"),
            make_record(2, 2, b"root: [start_game\n"),  # invalid YAML
            make_record(3, 3, b"start_game: {}\n"),  # no root
            make_field(1, b"\x08"),  # damaged record
            make_field(1, b""),  # no ID
            make_record(4, 4, b"root:\n  start_game: {}\n  name: Last\n"),
        )
        self.assertEqual([name for _, _, name in games], ["First", "Last"])

    def test_reads_games_of_any_size(self):
        """The sizes and IDs are chosen so that their encoding contains the tags of other fields"""
        for size in (60, 127, 128, 500, 1015, 1100, 1142, 2000, 16383, 16384, 70000):
            for install_id in (1, 8, 10, 16, 26, 300, 1032, 2064, 70000):
                with self.subTest(size=size, install_id=install_id):
                    games = self.parse(
                        make_game(5000, 3000, "First"),
                        make_game(install_id, size, "Game"),
                        make_game(5001, 3000, "Last"),
                    )
                    ids = [(game[0], game[2]) for game in games]
                    self.assertEqual(ids, [("5000", "First"), (str(install_id), "Game"), ("5001", "Last")])

    def test_launch_id(self):
        content = b"root: {start_game: {}, name: Game}"
        self.assertEqual(self.parse(make_record(300, 0, content)), [("300", "300", "Game")])
        self.assertEqual(self.parse(make_record(300, 301, content)), [("300", "301", "Game")])

    def test_other_record_with_the_same_id_does_not_hide_the_game(self):
        not_games = (
            b"",
            b"root: {name: DLC}",
            b"root: {name: DLC}\n# start_game",
            b"root: [broken\n",
            b"root: [start_game\n",
        )
        for content in not_games:
            with self.subTest(content=content):
                games = self.parse(make_game(7, 600, "Game"), make_record(7, 7, content))
                self.assertEqual(games, [("7", "7", "Game")])

    def test_ids_must_be_numbers(self):
        content = b"root: {start_game: {}, name: Game}"
        self.assertEqual(
            self.parse(make_record(b"ab", 1, content), make_record(1, b"ab", content), make_record(1, b"", content)), []
        )

    def test_unusual_yaml_values(self):
        self.assertEqual(self.parse(make_record(1, 1, b"root: {start_game: {}, name: 1404}")), [("1", "1", "1404")])
        content = b"root: {start_game: {}, name: gamename, installer: {game_identifier: 1404}}"
        self.assertEqual(self.parse(make_record(1, 1, content)), [("1", "1", "1404")])
        self.assertEqual(self.parse(make_record(1, 1, b"root: {start_game: {}, name: 0}")), [("1", "1", "0")])
        content = b"root: {start_game: {}, name: false, thumb_image: false, installer: {game_identifier: Game}}"
        games = list(self.parser.parse_games(make_record(1, 1, content)))
        self.assertEqual([(game["name"], game["thumbImage"]) for game in games], [("Game", "")])
        for value in ("null", "true", "5", "text", "[gamename]"):
            for section in (f"installer: {value}", f"localizations: {value}", f"localizations: {{default: {value}}}"):
                with self.subTest(section=section):
                    indent = "  " if section.startswith("installer") else ""
                    content = f"root:\n  start_game: {{}}\n  name: gamename\n{indent}{section}\n".encode()
                    self.assertEqual(self.parse(make_record(1, 1, content)), [("1", "1", "gamename")])
        for space_id in ("null", "[]", "{}"):
            with self.subTest(space_id=space_id):
                content = f"root: {{start_game: {{}}, name: Game, space_id: {space_id}}}".encode()
                games = list(self.parser.parse_games(make_record(1, 1, content)))
                self.assertEqual([game["spaceId"] for game in games], [""])
        for start_game in ("null", "{online: null}", "{online: {executables: null}}"):
            with self.subTest(start_game=start_game):
                content = f"root: {{start_game: {start_game}, name: Game}}".encode()
                self.assertEqual(self.parse(make_record(1, 1, content)), [("1", "1", "Game")])

    def test_unusable_identifier_does_not_hide_the_localized_name(self):
        for identifier in ("null", "false", "[]"):
            with self.subTest(identifier=identifier):
                content = (
                    f"root: {{start_game: {{}}, name: l1, installer: {{game_identifier: {identifier}}}}}\n"
                    "localizations: {default: {l1: Game}}"
                ).encode()
                self.assertEqual(self.parse(make_record(1, 1, content)), [("1", "1", "Game")])

    def test_record_without_a_name_does_not_replace_another(self):
        for name in ("null", "true", "2026-01-01", "[a]", "''"):
            with self.subTest(name=name):
                unnamed = make_record(7, 7, f"root: {{start_game: {{}}, name: {name}}}".encode())
                named = make_game(7, 600, "Game")
                self.assertEqual(self.parse(unnamed), [("7", "7", "")])
                self.assertEqual(self.parse(named, unnamed), [("7", "7", "Game")])
                self.assertEqual(self.parse(unnamed, named), [("7", "7", "Game")])

    def test_empty_localization_is_not_used(self):
        for value in ("null", "''"):
            with self.subTest(value=value):
                content = (
                    "root: {start_game: {}, name: Game, thumb_image: l1}\n"
                    f"localizations: {{default: {{l1: {value}}}}}"
                ).encode()
                games = list(self.parser.parse_games(make_record(1, 1, content)))
                self.assertEqual([game["thumbImage"] for game in games], [""])

    def test_registry_path(self):
        for path in ("relative: game.exe", "register: game.exe"):
            with self.subTest(path=path):
                executable = f"{{working_directory: {{register: HKEY}}, path: {{{path}}}}}"
                content = f"root: {{name: Game, start_game: {{online: {{executables: [{executable}]}}}}}}".encode()
                games = list(self.parser.parse_games(make_record(1, 1, content)))
                self.assertEqual([(game["registryPath"], game["exe"]) for game in games], [("HKEY", "game.exe")])

    def test_registry_path_must_be_text(self):
        """YAML can read it as a date, for example, which can't be saved as JSON"""
        for register, exe in (("2026-01-01", "game.exe"), ("HKEY", "2026-01-01")):
            with self.subTest(register=register, exe=exe):
                executable = f"{{working_directory: {{register: {register}}}, path: {{relative: {exe}}}}}"
                content = f"root: {{name: Game, start_game: {{online: {{executables: [{executable}]}}}}}}".encode()
                games = list(self.parser.parse_games(make_record(1, 1, content)))
                self.assertEqual([(game["registryPath"], game["exe"]) for game in games], [(None, None)])

    def test_ignores_what_is_not_a_game(self):
        self.assertEqual(self.parse(make_record(1, 1, b""), make_record(2, 2, b"root: {name: DLC}")), [])
        self.assertEqual(list(self.parser.parse_games(None)), [])

    def test_truncated_file(self):
        """The games before the damage are still listed"""
        first, last = make_game(1, 600, "First"), make_game(2, 600, "Last")
        for size in range(1, len(last)):
            with self.subTest(size=size), self.assertLogs(level="ERROR"):
                self.assertEqual(self.parse(first, last[:size]), [("1", "1", "First")])
