from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris import settings
from lutris.config import LutrisConfig
from lutris.util.test_config import setup_test_environment
from lutris.util.yaml import write_yaml_to_file

setup_test_environment()

TEST_SYSTEM_MAPPING_DICT = {
    "env": {
        "TEST1": "value1",
        "TEST2": "value2",
        "TEST4": "value4",
    },
    "env_notes": {
        "TEST2": "note2",
        "TEST4": "note4",
    },
    "system_only": {
        "key1": "behaviour",
        "key2": "centre",
        "key3": "grey",
    },
}

TEST_SYSTEM_CONFIG = {"system": TEST_SYSTEM_MAPPING_DICT}

TEST_RUNNER_CONFIG = {
    "exe": ":",
    "working_dir": "/dev/null",
    "system": {
        "env": {
            "TEST1": "runner_value1",
            "TEST3": "runner_value3",
        },
        "env_notes": {
            "TEST3": "runner_note3",
        },
    },
}

TEST_GAME_SYSTEM_OVERRIDE_DICT = {
    "env": {
        "TEST2": "game_value2",
        "TEST5": "value5",
    },
    "env_notes": {
        "TEST1": "game_note1",
        "TEST3": "game_note3",
        "TEST5": "note5",
    },
    "game_only": {
        "game_key": "game_needs_this",
    },
}

TEST_GAME_CONFIG = {"game": {"exe": "/dev/null"}, "system": TEST_GAME_SYSTEM_OVERRIDE_DICT}

TEST_GAME_CONFIG_ID = "test-game-0"

TEST_ENV_TYPE_INVALID_DICT = {"env": "Foo", "env_notes": ["notes1"], "game_only": -1}

TEST_BAD_GAME_CONFIG = {"system": TEST_ENV_TYPE_INVALID_DICT}


class TestLutrisConfigMerge(TestCase):
    """
    Test to verify the cascading functionality of the LutrisConfig class
    """

    def setUp(self) -> None:
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

        config_dir = self.tmp_path / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        config_dir_patcher = patch.object(settings, "CONFIG_DIR", str(config_dir))
        config_dir_patcher.start()
        runner_config_dir = config_dir / "runner"
        runner_config_dir_patcher = patch.object(settings, "RUNNERS_CONFIG_DIR", str(runner_config_dir))
        runner_config_dir_patcher.start()

        # Generate config yaml for ALL three levels (system, runner, game)
        system_config_path = config_dir / "system.yml"
        write_yaml_to_file(TEST_SYSTEM_CONFIG, str(system_config_path))

        runner_config_path = runner_config_dir / "linux.yml"
        runner_config_path.parent.mkdir(parents=True, exist_ok=True)
        write_yaml_to_file(TEST_RUNNER_CONFIG, str(runner_config_path))

        game_config_path = config_dir / f"games/{TEST_GAME_CONFIG_ID}.yml"
        game_config_path.parent.mkdir(parents=True, exist_ok=True)
        write_yaml_to_file(TEST_GAME_CONFIG, str(game_config_path))

        self.addCleanup(runner_config_dir_patcher.stop)
        self.addCleanup(config_dir_patcher.stop)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_system_config_dict_keys_are_not_overridden_with_system_level(self):
        with patch.object(LutrisConfig, "get_defaults", return_value={}):
            self._lutris_config = LutrisConfig("linux", TEST_GAME_CONFIG_ID, level="system")
            self.assertDictEqual(self._lutris_config.system_config, TEST_SYSTEM_MAPPING_DICT)

    def test_game_config_dict_override_system_config_dict_keys_with_game_level(self):
        with patch.object(LutrisConfig, "get_defaults", return_value={}):
            self._lutris_config = LutrisConfig("linux", TEST_GAME_CONFIG_ID, level="game")
            expected = {
                "env": {
                    "TEST1": "runner_value1",
                    "TEST2": "game_value2",
                    "TEST3": "runner_value3",
                    "TEST4": "value4",
                    "TEST5": "value5",
                },
                "env_notes": {
                    "TEST1": "game_note1",
                    "TEST2": "note2",
                    "TEST3": "game_note3",
                    "TEST4": "note4",
                    "TEST5": "note5",
                },
                "system_only": TEST_SYSTEM_MAPPING_DICT["system_only"],
                "game_only": TEST_GAME_SYSTEM_OVERRIDE_DICT["game_only"],
            }
            self.maxDiff = None
            self.assertDictEqual(self._lutris_config.system_config, expected)

    def test_config_with_non_dict_env_key_does_not_raise(self):
        # Replace the test config with the bad config with the invalid "env" type
        game_config_path = self.tmp_path / f"config/games/{TEST_GAME_CONFIG_ID}.yml"
        write_yaml_to_file(TEST_BAD_GAME_CONFIG, str(game_config_path))

        with patch.object(LutrisConfig, "get_defaults", return_value={}):
            self._lutris_config = LutrisConfig("linux", TEST_GAME_CONFIG_ID, level="game")
            expected = {
                "env": TEST_ENV_TYPE_INVALID_DICT["env"],
                "env_notes": TEST_ENV_TYPE_INVALID_DICT["env_notes"],
                "system_only": TEST_SYSTEM_MAPPING_DICT["system_only"],
                "game_only": TEST_ENV_TYPE_INVALID_DICT["game_only"],
            }
            self.maxDiff = None
            self.assertDictEqual(self._lutris_config.system_config, expected)
