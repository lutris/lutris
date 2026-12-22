"""Tests for the checks the uninstall dialog makes before deleting game files."""

import os
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from lutris import settings
from lutris.config import write_game_config
from lutris.database.games import add_game, delete_game
from lutris.gui.dialogs.uninstall_dialog import UninstallDialog, get_installed_games_in_directory
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestGamesInDirectory(TestCase):
    """Deleting a game's directory deletes every other game inside it, too."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.temp_dir = temp_dir.name
        config_dir = os.path.join(self.temp_dir, "config")
        os.makedirs(os.path.join(config_dir, "games"))
        patcher = patch.object(settings, "CONFIG_DIR", config_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_game(self, slug, directory, installed=1, **game_config):
        configpath = write_game_config(slug, {"game": game_config}) if game_config else ""
        game_id = add_game(
            name=slug, slug=slug, runner="linux", directory=directory, installed=installed, configpath=configpath
        )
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

    def test_finds_games_by_the_paths_in_their_config(self):
        """Games that were added manually have no directory"""
        expected = {
            self.add_game("exe", "", exe="/mnt/games/manual/game.exe"),
            self.add_game("prefix", "/mnt/other", exe="/mnt/other/game.exe", prefix="/mnt/games"),
            self.add_game("disks", "", main_file="/mnt/a.iso", disks=["/mnt/b.iso", "/mnt/games/c.iso"]),
            self.add_game("launch", "/mnt/other", launch_configs=[{"name": "Editor", "exe": "/mnt/games/edit"}]),
        }
        self.add_game("elsewhere", "", exe="/mnt/games-old/game", args="games/manual", year=1998, nothing=None)
        self.add_game("uninstalled", "", installed=0, exe="/mnt/games/uninstalled/game")
        self.assertEqual(get_installed_games_in_directory("/mnt/games"), expected)

    def test_finds_games_through_symlinks(self):
        games = os.path.join(self.temp_dir, "games")
        link = os.path.join(self.temp_dir, "link")
        os.makedirs(games)
        os.symlink(games, link)
        real = self.add_game("real", os.path.join(games, "a"))
        linked = self.add_game("linked", os.path.join(link, "b"))
        self.assertEqual(get_installed_games_in_directory(games), {real, linked})
        self.assertEqual(get_installed_games_in_directory(link), {real, linked})

    def test_broken_config_is_ignored(self):
        game_id = self.add_game("broken", "/mnt/games/broken", exe="/mnt/other/game")
        config_dir = os.path.join(settings.CONFIG_DIR, "games")
        for content in (b"\xff\xfe", b"- just\n- a list\n", b"game: {", b"\x00"):
            with self.subTest(content=content):
                for filename in os.listdir(config_dir):
                    with open(os.path.join(config_dir, filename), "wb") as config_file:
                        config_file.write(content)
                self.assertEqual(get_installed_games_in_directory("/mnt/games"), {game_id})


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
