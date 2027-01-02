from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris.config import LutrisConfig
from lutris.gui.config.game_common import GameDialogCommon
from lutris.runners.runner import Runner
from lutris.util.test_config import setup_test_environment

setup_test_environment()


def _make_dialog_stub(
    runner_name: str | None,
    game_config: dict | None = None,
    runner_config: dict | None = None,
    game_name: str = "Test Game",
    playtime: str = "",
    game: object | None = None,
) -> SimpleNamespace:
    info_box = SimpleNamespace(
        name_entry=SimpleNamespace(get_text=lambda: game_name),
        playtime_entry=SimpleNamespace(get_text=lambda: playtime),
    )
    lutris_config = LutrisConfig(runner_slug=runner_name, level="game")
    lutris_config.game_config = dict(game_config or {})
    if runner_config is not None:
        lutris_config.runner_config = dict(runner_config)
    return SimpleNamespace(
        info_box=info_box,
        runner_name=runner_name,
        lutris_config=lutris_config,
        game=game,
    )


class _DummyConditionalRunner(Runner):
    human_name = "Dummy Conditional"
    game_options = [
        {
            "option": "visible_req",
            "type": "string",
            "label": "Visible Required",
            "required": True,
        },
        {
            "option": "hidden_req",
            "type": "string",
            "label": "Hidden Required",
            "required": True,
            "visible": False,
        },
        {
            "option": "conditional_req",
            "type": "string",
            "label": "Conditional Required",
            "required": lambda _key, config: bool(config.game_config.get("need_extra")),
        },
    ]
    runner_options = []


class TestGameDialogValidation(TestCase):
    def _validate(self, dialog):
        with (
            patch("lutris.gui.config.game_common.ErrorDialog") as error_dialog,
            patch("lutris.gui.config.game_common.display_error") as display_error,
        ):
            result = GameDialogCommon.is_valid(dialog)
            return result, error_dialog, display_error

    def test_wine_empty_game_config_is_rejected(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("wine", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        self.assertIn("Executable", error_dialog.call_args.args[0])

    def test_wine_whitespace_only_exe_is_rejected(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("wine", game_config={"exe": "   "}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        self.assertIn("Executable", error_dialog.call_args.args[0])

    def test_wine_with_valid_exe_is_accepted(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("wine", game_config={"exe": "/games/test/game.exe"}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertTrue(valid)
        error_dialog.assert_not_called()

    def test_wine_invalid_args_still_rejected(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("wine", game_config={"exe": "/games/test/game.exe", "args": '"unclosed'}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        self.assertIn("Arguments", error_dialog.call_args.args[0])

    def test_linux_missing_exe_rejected_and_present_accepted(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("linux", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        self.assertIn("Executable", error_dialog.call_args.args[0])

        dialog_ok = _make_dialog_stub("linux", game_config={"exe": "/usr/bin/true"}, game=game)
        valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
        self.assertTrue(valid_ok)
        error_dialog_ok.assert_not_called()

    def test_steam_missing_appid_still_rejected(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("steam", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()

        dialog_ok = _make_dialog_stub("steam", game_config={"appid": "2633500"}, game=game)
        valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
        self.assertTrue(valid_ok)
        error_dialog_ok.assert_not_called()

    def test_flatpak_requires_appid(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("flatpak", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        self.assertIn("Application ID", error_dialog.call_args.args[0])

        dialog_ok = _make_dialog_stub("flatpak", game_config={"appid": "org.example.Game"}, game=game)
        valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
        self.assertTrue(valid_ok)
        error_dialog_ok.assert_not_called()

    def test_web_requires_url_and_accepts_non_file_url(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("web", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()

        dialog_ok = _make_dialog_stub("web", game_config={"main_file": "https://example.com/game"}, game=game)
        valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
        self.assertTrue(valid_ok)
        error_dialog_ok.assert_not_called()

    def test_libretro_requires_both_main_file_and_core(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("libretro", game_config={}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertFalse(valid)
        error_dialog.assert_called_once()
        message = error_dialog.call_args.args[0]
        self.assertIn("ROM file", message)
        self.assertIn("Core", message)

        dialog_partial = _make_dialog_stub("libretro", game_config={"main_file": "/roms/game.sfc"}, game=game)
        valid_partial, error_dialog_partial, _ = self._validate(dialog_partial)
        self.assertFalse(valid_partial)
        self.assertIn("Core", error_dialog_partial.call_args.args[0])

        dialog_ok = _make_dialog_stub(
            "libretro", game_config={"main_file": "/roms/game.sfc", "core": "snes9x"}, game=game
        )
        valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
        self.assertTrue(valid_ok)
        error_dialog_ok.assert_not_called()

    def test_json_and_emulator_runners_require_entry_point(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        for runner_name, option_key, sample_val in [
            ("dolphin", "main_file", "/roms/game.iso"),
            ("dosbox", "main_file", "/dos/game.exe"),
            ("easyrpg", "project_path", "/rpg/game"),
            ("ppsspp", "main_file", "/psp/game.iso"),
            ("vita3k", "title_id", "PCSG00042"),
        ]:
            with self.subTest(runner=runner_name):
                dialog = _make_dialog_stub(runner_name, game_config={}, game=game)
                valid, error_dialog, _ = self._validate(dialog)
                self.assertFalse(valid)
                error_dialog.assert_called_once()

                dialog_ok = _make_dialog_stub(runner_name, game_config={option_key: sample_val}, game=game)
                valid_ok, error_dialog_ok, _ = self._validate(dialog_ok)
                self.assertTrue(valid_ok)
                error_dialog_ok.assert_not_called()

    def test_runners_without_required_game_options_are_not_blocked(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        for runner_name in ("cemu", "fsuae", "mame", "scummvm", "zdoom"):
            with self.subTest(runner=runner_name):
                dialog = _make_dialog_stub(runner_name, game_config={}, game=game)
                valid, error_dialog, _ = self._validate(dialog)
                self.assertTrue(valid)
                error_dialog.assert_not_called()

    def test_cemu_with_compressed_rom_only_is_accepted(self):
        game = SimpleNamespace(is_installed=True, formatted_playtime="")
        dialog = _make_dialog_stub("cemu", game_config={"wua_rom": "/roms/game.wua"}, game=game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertTrue(valid)
        error_dialog.assert_not_called()

    def test_hidden_and_conditional_required_options(self):
        with patch("lutris.gui.config.game_common.import_runner", return_value=_DummyConditionalRunner):
            dialog = _make_dialog_stub("dummy", game_config={"visible_req": "ok"})
            valid, error_dialog, _ = self._validate(dialog)
            self.assertTrue(valid)
            error_dialog.assert_not_called()

            dialog_cond = _make_dialog_stub("dummy", game_config={"visible_req": "ok", "need_extra": True})
            valid_cond, error_dialog_cond, _ = self._validate(dialog_cond)
            self.assertFalse(valid_cond)
            error_dialog_cond.assert_called_once()
            self.assertIn("Conditional Required", error_dialog_cond.call_args.args[0])

    def test_missing_runner_and_missing_name_still_rejected(self):
        dialog_no_runner = _make_dialog_stub(None, game_config={})
        valid, error_dialog, _ = self._validate(dialog_no_runner)
        self.assertFalse(valid)
        error_dialog.assert_called_once()

        dialog_no_name = _make_dialog_stub("wine", game_config={"exe": "/games/test.exe"}, game_name="")
        valid_name, error_dialog_name, _ = self._validate(dialog_no_name)
        self.assertFalse(valid_name)
        error_dialog_name.assert_called_once()

    def test_uninstalled_game_with_no_required_options_runner_is_not_blocked(self):
        uninstalled_game = MagicMock(is_installed=False, formatted_playtime="")
        dialog = _make_dialog_stub("fsuae", game_config={}, game=uninstalled_game)
        valid, error_dialog, _ = self._validate(dialog)
        self.assertTrue(valid)
        error_dialog.assert_not_called()
