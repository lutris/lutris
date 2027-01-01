import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lutris.runners import yaml as yaml_runner
from lutris.runners.model_validator import validate
from lutris.util.log import logger
from lutris.util.test_config import setup_test_environment
from lutris.util.yaml import write_yaml_to_file

setup_test_environment()


class TestYamlValidateSystemRunners(unittest.TestCase):
    def test_validate_installed_runners(self):
        runners = [
            runner_class()
            for runner_class in yaml_runner.load_yaml_runners_from_dir(yaml_runner.YAML_RUNNER_SYSTEM_DIR).values()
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


class TestYamlLoadRunners(unittest.TestCase):
    """Test to verify that loading YAML runner defintions via load_yaml_runners_from_dir()
    do not raise exceptions
    """

    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.runner_dir = self.temp_path / "local/runners"
        self.runner_dir.mkdir(parents=True, exist_ok=True)

        yaml_runner_dir_patcher = patch.object(yaml_runner, "YAML_RUNNER_DIRS", [self.runner_dir])
        yaml_runner_dir_patcher.start()
        self.addCleanup(yaml_runner_dir_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_invalid_utf8_yaml_data_does_not_raise(self):
        full_path = self.runner_dir / "invalid-utf-8.yml"
        full_path.write_bytes(bytes.fromhex("f0 9f 98 f5 80 80 80 bf c0 af c0 80"))

        runner_dict = yaml_runner.load_yaml_runners()

        self.assertEqual(len(runner_dict), 0)

    def test_non_toplevel_dict_yaml_does_not_raise(self):
        for toplevel, text in [("string", r"71 \ desc!==`e@#:ription"), ("list", "[foo, bar]")]:
            with self.subTest(f"Yaml toplevel is {toplevel}", toplevel=toplevel):
                full_path = self.runner_dir / "bad.yml"
                full_path.write_text(text)

                runner_dict = yaml_runner.load_yaml_runners()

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
            write_yaml_to_file(definition, str(self.runner_dir / f"{definition['name']}.yml"))

        with self.assertLogs(logger, level="ERROR"):
            runner_dict = yaml_runner.load_yaml_runners()

        self.assertEqual(list(runner_dict), ["good-runner"])


TEST_SYSTEM_RELPATH = "system/runners/system_runner.yml"
TEST_LOCAL_RELPATH = "local/runners/override_runner.yml"
TEST_RUNNER_DEF_PATH_DICT = {
    TEST_SYSTEM_RELPATH: {
        "name": "yaml-runner",
        "human_name": "Your Yaml Runner",
        "description": "Runs Games Harder",
        "platforms": ["Windows", "Linux"],
        "download_url": "https://example.com",
        "flatpak_id": "net.lutris.system.test",
        "runnable_alone": False,
        "entry_point_option": "rom",
        "runner_executable": "yaml-runner",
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
        "name": "yaml-runner",
        "human_name": "My override for yaml runner",
        "description": "Runs Games medium?",
        "platforms": ["Network Switch", "Light Switch"],
        "download_url": "https://example.org",
        "flatpak_id": "net.lutris.local.test",
        "runnable_alone": True,
        "entry_point_option": "title_id",
        "runner_executable": "yaml-ultra-runner",
        "game_options": [{"option": "title_id", "type": "string", "label": "Title ID", "help": "help text"}],
        "runner_options": [],
        "system_options_override": [{"option": "disable_runtime", "default": False}],
    },
}


class TestYamlRunnerLoadPriority(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        local_path = self.temp_path / "local/runners"
        local_path.mkdir(parents=True, exist_ok=True)

        system_path = self.temp_path / "system/runners"
        system_path.mkdir(parents=True, exist_ok=True)

        yaml_runner_dir_patcher = patch.object(yaml_runner, "YAML_RUNNER_DIRS", [system_path, local_path])
        yaml_runner_dir_patcher.start()
        self.addCleanup(yaml_runner_dir_patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_user_runner_overrides_system_runner(self):
        for relpath, runner_def in TEST_RUNNER_DEF_PATH_DICT.items():
            full_path = self.temp_path / relpath
            write_yaml_to_file(runner_def, str(full_path))

        runner_dict = yaml_runner.load_yaml_runners()

        # The local runner should override the system runner so there should only be 1 entry
        self.assertEqual(len(runner_dict), 1)
        self.assertIn("yaml-runner", runner_dict.keys())
        full_local_path = self.temp_path / TEST_LOCAL_RELPATH
        runner = runner_dict["yaml-runner"]()
        self.assertEqual(full_local_path, runner.file_path)
        self.assertEqual("My override for yaml runner", runner.human_name)
