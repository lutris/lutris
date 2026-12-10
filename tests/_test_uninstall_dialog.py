"""Tests for the checks the uninstall dialog makes before deleting game files."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from lutris.database.games import add_game, delete_game
from lutris.gui.dialogs.uninstall_dialog import UninstallDialog, get_installed_games_in_directory
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestGamesInDirectory(TestCase):
    """Deleting a game's directory deletes every other game inside it, too."""

    def add_game(self, slug, directory, installed=1):
        game_id = add_game(name=slug, slug=slug, runner="linux", directory=directory, installed=installed)
        self.addCleanup(delete_game, game_id)
        return game_id

    def test_finds_games_in_and_under_the_directory(self):
        outer = self.add_game("outer", "/mnt/games")
        inner = self.add_game("inner", "/mnt/games/inner")
        self.add_game("elsewhere", "/mnt/other")
        self.add_game("lookalike", "/mnt/games-old")
        self.assertEqual(get_installed_games_in_directory("/mnt/games"), {outer, inner})

    def test_ignores_uninstalled_games_and_games_without_a_directory(self):
        self.add_game("uninstalled", "/mnt/games/uninstalled", installed=0)
        self.add_game("nowhere", "")
        self.assertEqual(get_installed_games_in_directory("/mnt/games"), set())


class TestSharedFlatpakRemoval(TestCase):
    def setUp(self):
        config = SimpleNamespace(game_config={"appid": "org.example.Engine"})
        self.games = [SimpleNamespace(id=game_id, config=config) for game_id in ("1", "2")]
        self.rows = [SimpleNamespace(game=g, uninstall_flatpak_checkbox=Mock()) for g in self.games]
        self.dialog = SimpleNamespace(games=[], get_game_removal_rows=lambda: self.rows[: len(self.dialog.games)])

    def select(self, games):
        self.dialog.games = games
        module = "lutris.gui.dialogs.uninstall_dialog"
        installed = [{"id": game.id} for game in self.games]
        with patch(module + ".get_games", return_value=installed) as query, patch(module + ".Game") as game:
            game.side_effect = {g.id: g for g in self.games}.__getitem__
            UninstallDialog.update_flatpak_checkboxes(self.dialog)
            query.assert_called_once_with(filters={"runner": "flatpak", "installed": 1})

    def test_removing_one_game_hides_uninstall_option(self):
        self.select(self.games[:1])
        checkbox = self.rows[0].uninstall_flatpak_checkbox
        checkbox.set_visible.assert_called_once_with(False)
        checkbox.set_active.assert_called_once_with(False)

    def test_adding_second_game_makes_uninstall_available_for_both(self):
        self.select(self.games[:1])
        self.select(self.games)
        for row in self.rows:
            row.uninstall_flatpak_checkbox.set_visible.assert_called_with(True)
