from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock

from gi.repository import Pango

from lutris.gui.dialogs.game_import import ImportGameDialog

FILENAME = "/roms/game.iso"
NAME = "Ratchet & Clank <Demo>"


class TestImportGameDialog(TestCase):
    def setUp(self):
        self.description_label = MagicMock()
        self.dialog = SimpleNamespace(
            checksum_labels={FILENAME: MagicMock()},
            description_labels={FILENAME: self.description_label},
            category_labels={FILENAME: MagicMock()},
        )

    def assert_name_is_shown(self):
        markup = self.description_label.set_markup.call_args.args[0]
        _success, _attributes, text, _accelerator = Pango.parse_markup(markup, -1, "\0")
        self.assertEqual(text, NAME)

    def test_existing_game_name_with_special_characters(self):
        game = SimpleNamespace(name=NAME, platform="Sony PlayStation 2")
        ImportGameDialog.display_existing_game_info(self.dialog, FILENAME, game)
        self.assert_name_is_shown()

    def test_new_game_name_with_special_characters(self):
        rom_set = {"name": NAME, "category": {"name": "Sony PlayStation 2 - Games"}}
        ImportGameDialog.display_new_game_info(self.dialog, FILENAME, rom_set, "checksum")
        self.assert_name_is_shown()
