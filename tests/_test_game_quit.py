"""Tests for the cleanup Lutris does when a game quits."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import PropertyMock, patch

from lutris.database.games import add_game, delete_game
from lutris.exceptions import LutrisError
from lutris.game import Game
from lutris.util.steam_runtime import Runtime
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestKeyboardLayoutReset(TestCase):
    """The US layout option only switches the layout on X11, so only X11 needs it put back."""

    def setUp(self):
        game_id = add_game(name="Some Game", slug="some-game", runner="linux", installed=1, configpath="some-game")
        self.addCleanup(delete_game, game_id)
        self.game = Game(game_id)
        self.game.state = self.game.STATE_STOPPED
        runner_class = type(self.game.runner)
        for mock_patch in (
            patch.object(
                runner_class, "system_config", new_callable=PropertyMock, return_value={"use_us_layout": True}
            ),
            patch("lutris.game.os.chdir"),
        ):
            mock_patch.start()
            self.addCleanup(mock_patch.stop)

    def quit_game(self, is_x11):
        with patch("lutris.game.is_display_x11", return_value=is_x11), patch("lutris.game.system.execute") as execute:
            self.game.on_game_quit()
        return execute

    def test_layout_is_reset_on_x11(self):
        execute = self.quit_game(is_x11=True)
        self.assertEqual(execute.call_args.args[0], ["setxkbmap"])

    def test_layout_is_left_alone_elsewhere(self):
        execute = self.quit_game(is_x11=False)
        execute.assert_not_called()


class TestMissingLibraryError(TestCase):
    """A game that exits for want of a library gets an error explaining which."""

    LIBRARY_ERROR = (
        "/games/Fish & Chips/scummvm_x86_64: error while loading shared libraries: "
        "libmad.so.0: cannot open shared object file: No such file or directory"
    )

    def setUp(self):
        game_id = add_game(name="Some Game", slug="some-game", runner="linux", installed=1, configpath="some-game")
        self.addCleanup(delete_game, game_id)
        self.game = Game(game_id)
        self.game.game_thread = SimpleNamespace(return_code="127", stdout="Starting\n%s\n" % self.LIBRARY_ERROR)

    def get_error(self, runtime):
        with patch.object(type(self.game.runner), "get_runtime", return_value=runtime):
            with self.assertRaises(LutrisError) as context:
                self.game.process_return_codes()
        return context.exception

    def test_error_shows_the_library_line(self):
        error = self.get_error(Runtime.HOST)
        self.assertEqual(error.message, self.LIBRARY_ERROR)
        self.assertIn("<b>", error.message_markup)
        self.assertIn("Fish &amp; Chips", error.message_markup)
        self.assertNotIn("container", error.message_markup)

    def test_error_in_a_container_suggests_the_host(self):
        error = self.get_error(Runtime.SCOUT)
        self.assertIn("None (run on the host system)", error.message)
        self.assertIn("Additional libraries", error.message_markup)
