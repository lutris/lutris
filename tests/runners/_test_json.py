import json
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import PropertyMock, patch

from lutris.config import LutrisConfig
from lutris.runners import import_runner
from lutris.runners import json as json_runner
from lutris.runners.model_validator import validate
from lutris.util.log import logger
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestJsonValidateSystemRunners(unittest.TestCase):
    def test_validate_installed_runners(self):
        runners = [
            runner_class()
            for runner_class in json_runner.load_json_runners_from_dir(json_runner.JSON_RUNNER_SYSTEM_DIR).values()
        ]
        for runner in runners:
            with self.subTest(runner.name):
                runner_messages = validate(runner.to_dict())
                error_messages = list(runner_messages.get_errors())
                self.assertEqual(
                    len(error_messages),
                    0,
                    f"Validation failed for runner at path '{runner.file_path}':\nErrors:\n"
                    + "\n".join(
                        [f"{runner_message.key_path}: {runner_message.message}" for runner_message in error_messages]
                    ),
                )


class TestJsonLoadRunners(unittest.TestCase):
    """Test to verify that loading YAML LOAD defintions via load_json_runners_from_dir()
    do not raise exceptions
    """

    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.runner_dir = self.temp_path / "local/runners"
        self.runner_dir.mkdir(parents=True, exist_ok=True)

        json_runner_dir_patcher = patch.object(json_runner, "JSON_RUNNER_DIRS", [self.runner_dir])
        json_runner_dir_patcher.start()
        self.addCleanup(json_runner_dir_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_invalid_utf8_json_data_does_not_raise(self):
        full_path = self.runner_dir / "invalid-utf-8.json"
        full_path.write_bytes(bytes.fromhex("f0 9f 98 f5 80 80 80 bf c0 af c0 80"))

        runner_dict = json_runner.load_json_runners()

        self.assertEqual(len(runner_dict), 0)

    def test_non_toplevel_dict_json_does_not_raise(self):
        for toplevel, text in [("string", r"71 \ desc!==`e@#:ription"), ("list", "[foo, bar]")]:
            with self.subTest(f"json toplevel is {toplevel}", toplevel=toplevel):
                full_path = self.runner_dir / "bad.json"
                full_path.write_text(text)

                runner_dict = json_runner.load_json_runners()

                self.assertEqual(len(runner_dict), 0)

    def test_invalid_runner_definition_is_skipped(self):
        """A definition that parses but fails validation is left out, and the others still load."""
        valid = {
            "name": "good-runner",
            "human_name": "Good Runner",
            "platforms": ["Linux"],
            "runner_executable": "good-runner",
            "game_options": [{"option": "main_file", "type": "file", "label": "Game"}],
        }
        invalid = dict(valid, name="bad-runner")
        del invalid["runner_executable"]
        for definition in (valid, invalid):
            (self.runner_dir / f"{definition['name']}.json").write_text(json.dumps(definition))

        with self.assertLogs(logger, level="ERROR"):
            runner_dict = json_runner.load_json_runners()

        self.assertEqual(list(runner_dict), ["good-runner"])


@dataclass
class TestPlayConfig:
    expected_play_dict: dict[str, Any] = field(default_factory=dict)
    game_config: dict[str, Any] = field(default_factory=dict)
    runner_config: dict[str, Any] = field(default_factory=dict)


class TestJsonAllBundledRunners(unittest.TestCase):
    TEST_VITA3K_TITLE_ID = "PCSG00009"
    entry_point_path: str

    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        entry_path = self.temp_path / "game_file"
        entry_path.touch()
        self.entry_point_path = str(entry_path)
        self.addCleanup(self.temp_dir.cleanup)

    def _test_create_bundled_play_config_test(self) -> TestPlayConfig:
        TEST_RUNNERS_LIST = [
            "86box",
            "ags",
            "basiliskii",
            "citra",
            "colem",
            "desmume",
            "dgen",
            "frotz",
            "melonds",
            "mgba",
            "microm8",
            "minivmac",
            "pcem",
            "ppsspp",
            "rosaliesmupengui",
            "ruffle",
            "sheepshaver",
            "speccy",
            "stella",
            "supermodel",
            "tic80",
            "virtualjaguar",
            "vita3k",
        ]

        test_play = TestPlayConfig()

        for runner_name in TEST_RUNNERS_LIST:
            test_play.expected_play_dict[runner_name] = {
                "args": [],
            }
            test_play.game_config[runner_name] = {}
            test_play.runner_config[runner_name] = {}
            match runner_name:
                case "86box":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "-C",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "ags":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "--gfxfilter",
                        "stdscale",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["filter"] = "stdscale"
                case "basiliskii":
                    test_play.expected_play_dict[runner_name]["args"] = ["--config", self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "citra":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "colem":
                    test_play.expected_play_dict[runner_name]["args"] = ["-sound 22050", self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "desmume":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "dgen":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "-f",
                        "-P",
                        "-R",
                        "X",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["pal"] = True
                    test_play.runner_config[runner_name]["region"] = "X"
                case "frotz":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["story"] = self.entry_point_path
                case "melonds":
                    test_play.expected_play_dict[runner_name]["args"] = ["--fullscreen", self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "mgba":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "microm8":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "-fullscreen",
                        "-bw",
                        "-drive1wp",
                        "-drive1",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["fullscreen"] = True
                    test_play.runner_config[runner_name]["bw"] = True
                    test_play.runner_config[runner_name]["wp"] = True
                case "minivmac":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "pcem":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "--config",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "ppsspp":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "--pause-menu-exit",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "rosaliesmupengui":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "ruffle":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "--force-align",
                        "--graphics",
                        "default",
                        "--power",
                        "high",
                        "--proxy",
                        "test",
                        "--no-gui",
                        "--open-url-mode",
                        "allow",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["force_align"] = True
                    test_play.runner_config[runner_name]["proxy"] = "test"
                    test_play.runner_config[runner_name]["open_url_mode"] = "allow"
                case "sheepshaver":
                    test_play.expected_play_dict[runner_name]["args"] = ["--config", self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "speccy":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "-16",
                        "-48",
                        "-128",
                        "-2+",
                        "-2a+",
                        "-3+",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["16kb"] = True
                    test_play.runner_config[runner_name]["48kb"] = True
                    test_play.runner_config[runner_name]["128kb"] = True
                    test_play.runner_config[runner_name]["2plus"] = True
                    test_play.runner_config[runner_name]["2aplus"] = True
                    test_play.runner_config[runner_name]["3plus"] = True
                case "stella":
                    test_play.expected_play_dict[runner_name]["args"] = [self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "supermodel":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "-net",
                        "-fullscreen",
                        "-wide-screen",
                        "-wide-bg",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["fullscreen"] = True
                    test_play.runner_config[runner_name]["ws"] = True
                    test_play.runner_config[runner_name]["wbg"] = True
                case "tic80":
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "--fullscreen",
                        "--soft",
                        "--skip",
                        "--volume=0",
                        self.entry_point_path,
                    ]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                    test_play.runner_config[runner_name]["fullscreen"] = True
                    test_play.runner_config[runner_name]["software_rendering"] = True
                    test_play.runner_config[runner_name]["skip"] = True
                    test_play.runner_config[runner_name]["nosound"] = True
                case "virtualjaguar":
                    test_play.expected_play_dict[runner_name]["args"] = ["--fullscreen", self.entry_point_path]
                    test_play.game_config[runner_name]["main_file"] = self.entry_point_path
                case "vita3k":
                    # Vita3K does not use a path, but a title ID of an installed PS Vita game
                    test_play.expected_play_dict[runner_name]["args"] = [
                        "-F",
                        "-c",
                        "test_path",
                        "-f",
                        "-r",
                        self.TEST_VITA3K_TITLE_ID,
                    ]
                    test_play.game_config[runner_name]["title_id"] = self.TEST_VITA3K_TITLE_ID
                    test_play.runner_config[runner_name]["config"] = "test_path"
                    test_play.runner_config[runner_name]["load-config"] = True

        return test_play

    def test_play_for_bundled_runners(self):
        test_play_config = self._test_create_bundled_play_config_test()
        for runner_name, expected_play_dict in test_play_config.expected_play_dict.items():
            with self.subTest(f"Testing play for runner {runner_name}", runner=runner_name):
                lutris_config = LutrisConfig(runner_slug=runner_name)
                lutris_config.game_config.update(test_play_config.game_config[runner_name])
                lutris_config.runner_config.update(test_play_config.runner_config[runner_name])
                runner = import_runner(runner_name)(lutris_config)
                with (
                    patch.object(runner, "get_executable", return_value="."),
                    patch.object(type(runner), "sniper_enabled", new_callable=PropertyMock, return_value=False),
                ):
                    self.assertIsNotNone(runner)

                    expected_play_command = runner.get_command() + expected_play_dict["args"]
                    # Disable Steam sniper runtime getting in the way of the test
                    play_dict = runner.play()
                    actual_play_command = play_dict["command"]

                    self.assertSequenceEqual(actual_play_command, expected_play_command)


TEST_SYSTEM_RELPATH = "system/runners/system_runner.json"
TEST_LOCAL_RELPATH = "local/runners/override_runner.json"
TEST_RUNNER_DEF_PATH_DICT = {
    TEST_SYSTEM_RELPATH: {
        "name": "json-runner",
        "human_name": "My Json Runner",
        "description": "Runs Games",
        "platforms": ["Windows", "Linux"],
        "download_url": "https://example.com",
        "flatpak_id": "net.lutris.system.test",
        "runnable_alone": False,
        "entry_point_option": "rom",
        "runner_executable": "json-runner",
        "game_options": [{"option": "rom", "type": "file", "label": "Path to Game", "help": "help text"}],
        "runner_options": [
            {
                "option": "fullscreen",
                "type": "bool",
                "label": "Fullscreen",
                "default": True,
                "argument": "--fullscreen",
                "help": "Start Game in fullscreen mode.",
            }
        ],
        "system_options_override": [{"option": "disable_runtime", "default": True}],
        "env": {"SDL_VIDEODRIVER": "x11"},
        "working_dir": "runner",
    },
    TEST_LOCAL_RELPATH: {
        "name": "json-runner",
        "human_name": "My override for runner",
        "description": "Runs Games better",
        "platforms": ["TexMexBox", "FiletStation 7"],
        "download_url": "https://example.org",
        "flatpak_id": "net.lutris.local.test",
        "runnable_alone": True,
        "entry_point_option": "title_id",
        "runner_executable": "json-hyper-runner",
        "game_options": [{"option": "title_id", "type": "string", "label": "Title ID", "help": "help text"}],
        "runner_options": [],
        "system_options_override": [{"option": "disable_runtime", "default": False}],
    },
}


class TestJsonRunnerLoadPriority(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        local_path = self.temp_path / "local/runners"
        local_path.mkdir(parents=True, exist_ok=True)

        system_path = self.temp_path / "system/runners"
        system_path.mkdir(parents=True, exist_ok=True)

        json_runner_dir_patcher = patch.object(json_runner, "JSON_RUNNER_DIRS", [system_path, local_path])
        json_runner_dir_patcher.start()
        self.addCleanup(json_runner_dir_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_user_runner_overrides_system_runner(self):
        for relpath, runner_def in TEST_RUNNER_DEF_PATH_DICT.items():
            full_path = self.temp_path / relpath
            with full_path.open("w") as file_io:
                json.dump(
                    runner_def,
                    file_io,
                )

        runner_dict = json_runner.load_json_runners()

        # The local runner should override the system runner so there should only be 1 entry
        self.assertEqual(len(runner_dict), 1)
        self.assertIn("json-runner", runner_dict.keys())
        full_local_path = self.temp_path / TEST_LOCAL_RELPATH
        runner = runner_dict["json-runner"]()
        self.assertEqual(full_local_path, runner.file_path)
        self.assertEqual("My override for runner", runner.human_name)
