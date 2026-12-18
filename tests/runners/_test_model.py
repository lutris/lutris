import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import MagicMock, PropertyMock, patch

from lutris.exceptions import MisconfigurationError, MissingGameExecutableError
from lutris.runners.model import DEFAULT_ENTRY_POINT_OPTION, ModelRunner, _to_platform_dict
from lutris.runners.model_validator import RunnerValidationError
from lutris.util.test_config import setup_test_environment

setup_test_environment()

TEST_RUNNER_DICT = {
    "name": "model-runner",
    "human_name": "ModelRunner",
    "description": "Model Description",
    "platforms": ["Windows", "Linux"],
    "download_url": "https://lutris.net",
    "flatpak_id": "net.lutris.model.test",
    "runnable_alone": False,
    "entry_point_option": "rom",
    "runner_executable": "model-runner",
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
}


TEST_OPTION_TYPES_DICT_TEMPLATE = {
    "name": "model-runner",
    "human_name": "ModelRunner",
    "description": "Model Description",
    "platforms": ["Windows", "Linux"],
    "download_url": "https://lutris.net",
    "flatpak_id": "net.lutris.model.test",
    "runnable_alone": False,
    "entry_point_option": "rom",
    "runner_executable": "model-runner",
    "game_options": [{"option": "rom", "type": "file", "label": "Path to Game", "help": "help text"}],
    "runner_options": [],
    "system_options_override": [{"option": "disable_runtime", "default": True}],
    "env": {"SDL_VIDEODRIVER": "x11"},
    "working_dir": "runner",
}


TEST_REQUIRED_STRING_KEYS = {
    "human_name",
    "runner_executable",
}


class OptionConfigParams(NamedTuple):
    runner_config: dict[str, Any]
    expected_command_args: list[str | bool | int | float]
    expected_result: bool


class OptionTestParams(NamedTuple):
    option_dict: dict[str, Any]
    option_configs: list[OptionConfigParams]


TEST_OPTIONAL_STRING_KEYS = {"description", "flatpak_id", "download_url", "entry_point_option"}


TEST_OPTION_TYPES_PARAMS: list[OptionTestParams] = [
    OptionTestParams(
        {
            "option": "bool_argument",
            "type": "bool",
            "label": "Bool",
            "default": True,
            "argument": "--bool",
        },
        [
            OptionConfigParams({"bool_argument": True}, ["--bool"], True),
            OptionConfigParams({"bool_argument": False}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "bool_no_argument",
            "type": "bool",
            "label": "Bool",
            "default": False,
        },
        [
            OptionConfigParams({"bool_no_argument": True}, [], True),
            OptionConfigParams({"bool_no_argument": False}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "bool_empty_argument",
            "type": "bool",
            "label": "Bool",
            "default": True,
            "argument": "",
        },
        [
            OptionConfigParams({"bool_empty_argument": True}, [], True),
            OptionConfigParams({"bool_empty_argument": False}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "label",
            "type": "label",
            "label": "This is a Note",
        },
        [
            OptionConfigParams({"label": "Could be any type"}, [], True),
            OptionConfigParams({"label": False}, [], True),
            OptionConfigParams({"label": 42}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "string_argument", "type": "string", "argument": "--string", "label": "String"},
        [
            OptionConfigParams({"string_argument": "True"}, ["--string", "True"], True),
            OptionConfigParams({"string_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "string_no_argument", "type": "string", "label": "String"},
        [
            OptionConfigParams({"string_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"string_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "string_with_empty_argument", "type": "string", "argument": "", "label": "String"},
        [
            OptionConfigParams({"string_with_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"string_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "range_argument", "type": "range", "argument": "--range", "label": "Range", "min": "0", "max": "1"},
        [
            OptionConfigParams({"range_argument": "True"}, ["--range", "True"], True),
            OptionConfigParams({"range_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "range_no_argument", "type": "range", "label": "Range", "min": 0, "max": "1"},
        [
            OptionConfigParams({"range_no_argument": 1}, ["1"], True),
            OptionConfigParams({"range_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "range_with_empty_argument",
            "type": "range",
            "argument": "",
            "label": "Range",
            "min": "3",
            "max": 2,
        },
        [
            OptionConfigParams({"range_with_empty_argument": "17"}, ["17"], True),
            OptionConfigParams({"range_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "file_argument", "type": "file", "argument": "--file", "label": "File"},
        [
            OptionConfigParams({"file_argument": "True"}, ["--file", "True"], True),
            OptionConfigParams({"file_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "file_no_argument", "type": "file", "label": "File"},
        [
            OptionConfigParams({"file_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"file_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "file_with_empty_argument", "type": "file", "argument": "", "label": "File"},
        [
            OptionConfigParams({"file_with_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"file_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "directory_argument", "type": "directory", "argument": "--directory", "label": "Directory"},
        [
            OptionConfigParams({"directory_argument": "True"}, ["--directory", "True"], True),
            OptionConfigParams({"directory_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "directory_no_argument", "type": "directory", "label": "Directory"},
        [
            OptionConfigParams({"directory_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"directory_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "directory_with_empty_argument", "type": "directory", "argument": "", "label": "Directory"},
        [
            OptionConfigParams({"directory_with_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"directory_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "multiple_file_argument",
            "type": "multiple_file",
            "argument": "--multiple-file",
            "label": "Multi File",
        },
        [
            OptionConfigParams({"multiple_file_argument": "True"}, ["--multiple-file", "True"], True),
            OptionConfigParams({"multiple_file_argument": "True False"}, ["--multiple-file", "True False"], True),
            OptionConfigParams({"multiple_file_argument": ["True False"]}, ["--multiple-file", "True False"], True),
            OptionConfigParams(
                {"multiple_file_argument": ["True", "False"]}, ["--multiple-file", "True", "False"], True
            ),
            OptionConfigParams({"multiple_file_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "multiple_file_no_argument", "type": "multiple_file", "label": "Multi File"},
        [
            OptionConfigParams({"multiple_file_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"multiple_file_no_argument": "True False"}, ["True False"], True),
            OptionConfigParams({"multiple_file_no_argument": ["True False"]}, ["True False"], True),
            OptionConfigParams({"multiple_file_no_argument": ["True", "False"]}, ["True", "False"], True),
            OptionConfigParams({"multiple_file_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "multiple_file_with_empty_argument", "type": "multiple_file", "argument": "", "label": "Multi File"},
        [
            OptionConfigParams({"multiple_file_with_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"multiple_file_with_empty_argument": "True False"}, ["True False"], True),
            OptionConfigParams({"multiple_file_with_empty_argument": ["True False"]}, ["True False"], True),
            OptionConfigParams({"multiple_file_with_empty_argument": ["True", "False"]}, ["True", "False"], True),
            OptionConfigParams({"multiple_file_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "command_line_argument",
            "type": "command_line",
            "argument": "--command-line",
            "label": "Command Line",
        },
        [
            OptionConfigParams({"command_line_argument": "True"}, ["--command-line", "True"], True),
            OptionConfigParams({"command_line_argument": "True False"}, ["--command-line", "True", "False"], True),
            OptionConfigParams({"command_line_argument": '"True False"'}, ["--command-line", "True False"], True),
            OptionConfigParams({"command_line_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "command_line_no_argument", "type": "command_line", "label": "Command Line"},
        [
            OptionConfigParams({"command_line_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"command_line_no_argument": "True False"}, ["True", "False"], True),
            OptionConfigParams({"command_line_no_argument": '"True False"'}, ["True False"], True),
            OptionConfigParams({"command_line_no_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "command_line_with_empty_argument", "type": "command_line", "argument": "", "label": "Command Line"},
        [
            OptionConfigParams({"command_line_with_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"command_line_with_empty_argument": "True False"}, ["True", "False"], True),
            OptionConfigParams({"command_line_with_empty_argument": '"True False"'}, ["True False"], True),
            OptionConfigParams({"command_line_with_empty_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "mapping_argument", "type": "mapping", "argument": "--mapping", "label": "Key-Val Map"},
        [
            OptionConfigParams(
                {"mapping_argument": {"foo": "True", "bar": 1}}, ["--mapping", "foo=True", "--mapping", "bar=1"], True
            ),
            OptionConfigParams({"mapping_argument": "NotADictShouldNotAddArguments"}, [], True),
            OptionConfigParams({"mapping_argument": ""}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "mapping_no_argument", "type": "mapping", "label": "Key-Val Map"},
        [
            OptionConfigParams({"mapping_no_argument": {"foo": "True", "bar": 1}}, ["foo=True", "bar=1"], True),
            OptionConfigParams({"mapping_no_argument": "NotADictShouldNotAddArguments"}, [], True),
            OptionConfigParams({"mapping_no_argument": False}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {"option": "mapping_empty_argument", "type": "mapping", "argument": "", "label": "Key-Val Map"},
        [
            OptionConfigParams({"mapping_empty_argument": {"foo": "True", "bar": 1}}, ["foo=True", "bar=1"], True),
            OptionConfigParams({"mapping_empty_argument": "NotADictShouldNotAddArguments"}, [], True),
            OptionConfigParams({"mapping_empty_argument": False}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_argument",
            "type": "choice",
            "argument": "--choice",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_argument": "True"}, ["--choice", "True"], True),
            OptionConfigParams({"choice_argument": 7}, ["--choice", 7], True),
            OptionConfigParams({"choice_argument": False}, ["--choice", False], True),
            OptionConfigParams({"choice_argument": 14.0}, ["--choice", 14.0], True),
            # Having an empty string choice make sense for selecting from a drop-down
            OptionConfigParams({"choice_argument": ""}, ["--choice", ""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_no_argument",
            "type": "choice",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_no_argument": 7}, [7], True),
            OptionConfigParams({"choice_no_argument": False}, [False], True),
            OptionConfigParams({"choice_no_argument": 14.0}, [14.0], True),
            # Having an empty string choice make sense for selecting from a drop-down
            OptionConfigParams({"choice_no_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_no_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_empty_argument",
            "type": "choice",
            "argument": "",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_empty_argument": 7}, [7], True),
            OptionConfigParams({"choice_empty_argument": False}, [False], True),
            OptionConfigParams({"choice_empty_argument": 14.0}, [14.0], True),
            # Having an empty string choice make sense for selecting from a drop-down
            OptionConfigParams({"choice_empty_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_empty_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_entry_argument",
            "type": "choice_with_entry",
            "argument": "choice-with-entry",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_entry_argument": "True"}, ["choice-with-entry", "True"], True),
            OptionConfigParams({"choice_with_entry_argument": 7}, ["choice-with-entry", 7], True),
            OptionConfigParams({"choice_with_entry_argument": False}, ["choice-with-entry", False], True),
            OptionConfigParams({"choice_with_entry_argument": 14.0}, ["choice-with-entry", 14.0], True),
            # Having an empty string choice_with_entry make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_entry_argument": ""}, ["choice-with-entry", ""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_entry_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_entry_no_argument",
            "type": "choice_with_entry",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_entry_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_with_entry_no_argument": 7}, [7], True),
            OptionConfigParams({"choice_with_entry_no_argument": False}, [False], True),
            OptionConfigParams({"choice_with_entry_no_argument": 14.0}, [14.0], True),
            # Having an empty string choice_with_entry make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_entry_no_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_entry_no_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_entry_empty_argument",
            "type": "choice_with_entry",
            "argument": "",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_entry_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_with_entry_empty_argument": 7}, [7], True),
            OptionConfigParams({"choice_with_entry_empty_argument": False}, [False], True),
            OptionConfigParams({"choice_with_entry_empty_argument": 14.0}, [14.0], True),
            # Having an empty string choice_with_entry make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_entry_empty_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_entry_empty_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_search_argument",
            "type": "choice_with_search",
            "argument": "choice-with-search",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_search_argument": "True"}, ["choice-with-search", "True"], True),
            OptionConfigParams({"choice_with_search_argument": 7}, ["choice-with-search", 7], True),
            OptionConfigParams({"choice_with_search_argument": False}, ["choice-with-search", False], True),
            OptionConfigParams({"choice_with_search_argument": 14.0}, ["choice-with-search", 14.0], True),
            # Having an empty string choice_with_search make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_search_argument": ""}, ["choice-with-search", ""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_search_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_search_no_argument",
            "type": "choice_with_search",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_search_no_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_with_search_no_argument": 7}, [7], True),
            OptionConfigParams({"choice_with_search_no_argument": False}, [False], True),
            OptionConfigParams({"choice_with_search_no_argument": 14.0}, [14.0], True),
            # Having an empty string choice_with_search make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_search_no_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_search_no_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
    OptionTestParams(
        {
            "option": "choice_with_search_empty_argument",
            "type": "choice_with_search",
            "argument": "",
            "label": "Dropdown Menu",
            "choices": {"Key1", "True"},
        },
        [
            OptionConfigParams({"choice_with_search_empty_argument": "True"}, ["True"], True),
            OptionConfigParams({"choice_with_search_empty_argument": 7}, [7], True),
            OptionConfigParams({"choice_with_search_empty_argument": False}, [False], True),
            OptionConfigParams({"choice_with_search_empty_argument": 14.0}, [14.0], True),
            # Having an empty string choice_with_search make sense for selecting from a drop-down
            OptionConfigParams({"choice_with_search_empty_argument": ""}, [""], True),
            # Check 'off' special case here
            OptionConfigParams({"choice_with_search_empty_argument": "off"}, [], True),
            OptionConfigParams({}, [], True),
        ],
    ),
]


def generate_runner_dict_for_option_test(test_param: OptionTestParams) -> dict[str, Any]:
    test_dict = TEST_OPTION_TYPES_DICT_TEMPLATE.copy()
    test_dict["runner_options"] = [test_param.option_dict]
    return test_dict


class TestModelRunner(unittest.TestCase):
    def setUp(self):
        self.runner = ModelRunner()

    def test_create_model_runner(self):
        self.assertEqual(self.runner.entry_point_option, DEFAULT_ENTRY_POINT_OPTION)

    def test_platforms_list(self):
        """A list of platforms names each platform after itself."""
        self.assertEqual(
            _to_platform_dict(["Commodore 64", "Commodore 128"]),
            {"Commodore 64": "Commodore 64", "Commodore 128": "Commodore 128"},
        )

    def test_platforms_dict(self):
        """A dict of platforms maps each Lutris platform name onto the runner's own code for it."""
        self.assertEqual(
            _to_platform_dict({"Commodore 64": "c64", "Commodore 128": "c128"}),
            {"Commodore 64": "c64", "Commodore 128": "c128"},
        )

    def test_platforms_invalid(self):
        """Anything but a list or a dict of platforms is rejected."""
        with self.assertRaises(ValueError):
            _to_platform_dict("Commodore 64")

    def test_init_from_dict(self):
        test_dict_with_array_platforms = TEST_RUNNER_DICT
        test_dict_with_dict_platforms = TEST_RUNNER_DICT.copy()
        test_dict_with_dict_platforms["platforms"] = {
            platform: platform for platform in TEST_RUNNER_DICT.get("platforms", [])
        }
        # The runner dict should be saved out with the "platforms" key pointing to a dict
        expected_dict = test_dict_with_dict_platforms

        # Test with the "platforms" key set to an array
        self.runner.from_dict(test_dict_with_array_platforms)
        output_dict = self.runner.to_dict()
        self.assertDictEqual(output_dict, expected_dict)

        # Test with the "platforms" key set to a dict
        self.runner.from_dict(test_dict_with_dict_platforms)
        output_dict = self.runner.to_dict()
        self.assertDictEqual(output_dict, expected_dict)

    def test_runner_with_no_runner_name_uses_file_path_stem(self):
        test_dict = TEST_RUNNER_DICT.copy()
        # Remove the "name" field from the runner
        test_dict.pop("name")

        mock_path = Path("/path/to/Runner_override-x86")
        with patch.object(ModelRunner, "file_path", new_callable=PropertyMock, return_value=mock_path):
            self.runner.from_dict(test_dict)
        # verify the input dictionary was not modified
        self.assertNotIn("name", test_dict)

        # verify the output dictionary is set to runer path stem
        output_dict = self.runner.to_dict()
        self.assertIn("name", output_dict)
        self.assertEqual(output_dict["name"], mock_path.stem)

    # model.play test
    @patch("lutris.runners.runner.Runner.get_executable")
    @patch("os.path.isfile")
    @patch("lutris.util.system.path_exists")
    def test_play_valid_game_succeeds(self, mock_path_exists, mock_isfile, mock_get_executable):
        rom_name = "good_game"
        mock_path_exists.return_value = True
        mock_isfile.return_value = True
        mock_config = MagicMock()
        mock_config.game_config = {"rom": rom_name}
        mock_config.runner_config = {"fullscreen": True}

        mock_get_executable.return_value = "/path/to/model-runner"

        self.runner.from_dict(TEST_RUNNER_DICT)
        self.runner.config = mock_config
        expected = {
            "command": self.runner.get_command() + ["--fullscreen", rom_name],
            "env": {"SDL_VIDEODRIVER": "x11"},
            "working_dir": "/path/to",
        }
        self.assertDictEqual(self.runner.play(), expected)

    @patch("os.path.isfile")
    @patch("lutris.util.system.path_exists")
    def test_play_missing_game_fails(self, mock_path_exists, mock_isfile):
        rom_name = "good_game"
        mock_path_exists.return_value = False
        mock_isfile.return_value = True
        mock_config = MagicMock()
        mock_config.game_config = {"rom": rom_name}
        mock_config.runner_config = {"fullscreen": True}

        self.runner.from_dict(TEST_RUNNER_DICT)
        self.runner.config = mock_config
        with self.assertRaises(MissingGameExecutableError):
            self.runner.play()

    @patch("lutris.runners.runner.Runner.get_executable")
    @patch("os.path.isfile")
    @patch("lutris.util.system.path_exists")
    def test_play_for_all_option_types(self, mock_path_exists, mock_isfile, mock_get_executable):
        for test_param in TEST_OPTION_TYPES_PARAMS:
            test_dict = generate_runner_dict_for_option_test(test_param)
            option_name = test_param.option_dict["option"]
            for runner_config, expected_commang_args, _ in test_param.option_configs:
                with self.subTest(
                    f"Testing play for option {option_name}", option=option_name, runner_config=runner_config
                ):
                    rom_name = "good_game"
                    mock_path_exists.return_value = True
                    mock_isfile.return_value = True
                    mock_config = MagicMock()
                    mock_config.game_config = {"rom": rom_name}
                    mock_config.runner_config = runner_config

                    mock_get_executable.return_value = "/path/to/model-runner"

                    try:
                        self.runner.from_dict(test_dict)
                    except RunnerValidationError as err:
                        self.fail(err)
                    self.runner.config = mock_config
                    expected = {
                        "command": self.runner.get_command() + expected_commang_args + ["good_game"],
                        "env": {"SDL_VIDEODRIVER": "x11"},
                        "working_dir": "/path/to",
                    }
                    play_dict = self.runner.play()
                    self.assertSequenceEqual(play_dict["command"], expected["command"])

    ## get_platform tests
    def test_get_platform_with_with_platform_key_succeeds(self):
        mock_config = MagicMock()
        mock_config.game_config = {"platform": "Linux"}

        self.runner.from_dict(TEST_RUNNER_DICT)
        self.runner.config = mock_config
        self.assertEqual(self.runner.get_platform(), "Linux")

    def test_get_platform_with_without_platform_key_returns_first_key(self):
        mock_config = MagicMock()
        mock_config.game_config = {}

        self.runner.from_dict(TEST_RUNNER_DICT)
        self.runner.config = mock_config
        self.assertEqual(self.runner.get_platform(), TEST_RUNNER_DICT["platforms"][0])

    def test_get_platform_succeeds_if_platforms_key_is_dict(self):
        mock_config = MagicMock()
        mock_config.game_config = {"platform": "Pocket Challenge V2"}

        valid_runner_dict = deepcopy(TEST_RUNNER_DICT)
        valid_runner_dict["platforms"] = {
            "Bandai WonderSwan Color": "WonderSwan Color",
            "Benesse Pocket Challenge V2": "Pocket Challenge V2",
        }
        self.runner.from_dict(valid_runner_dict)
        self.runner.config = mock_config
        self.assertEqual(self.runner.get_platform(), "Benesse Pocket Challenge V2")

    @patch("lutris.runners.runner.Runner.get_executable")
    @patch("os.path.isfile")
    @patch("lutris.util.system.path_exists")
    def test_play_runner_working_dir_set_to_flatpak_does_not_set_key(
        self, mock_path_exists, mock_isfile, mock_get_executable
    ):
        rom_name = "good_game"
        mock_path_exists.return_value = True
        mock_isfile.return_value = True
        mock_config = MagicMock()
        mock_config.game_config = {"rom": rom_name}
        mock_config.runner_config = {"fullscreen": True}

        self.runner.from_dict(TEST_RUNNER_DICT)
        self.runner.config = mock_config
        with (
            patch("lutris.util.flatpak.is_app_installed", return_value=True),
            patch(
                "lutris.util.flatpak.get_run_command",
                return_value=["flatpak", "run", "--command=net.lutris.model-runner"],
            ),
        ):
            # Mock the exception so that the flatpak path is found
            mock_get_executable.side_effect = MisconfigurationError("Executable could not be found")
            expected = {
                "command": self.runner.get_command() + ["--fullscreen", rom_name],
                "env": {"SDL_VIDEODRIVER": "x11"},
            }
            self.assertDictEqual(self.runner.play(), expected)


class TestModelRunnerCache(unittest.TestCase):
    def test_runner_uses_cache_with_valid_file_path_on_init(self):
        test_dict = TEST_RUNNER_DICT.copy()

        with (
            patch.object(ModelRunner, "file_path", new_callable=PropertyMock, return_value="MyPath1"),
            patch.object(ModelRunner, "_cached_runner_specs", new_callable=dict),
        ):
            # Patch the cached runner specs so that cached runners don't interfere with other test
            model_runner = ModelRunner(use_cache=True)
            model_runner.from_dict(test_dict, update_cache=True)
            self.assertEqual(model_runner.human_name, "ModelRunner")

            new_model_runner = ModelRunner(use_cache=True)
            self.assertEqual(new_model_runner.human_name, "ModelRunner")

            # Now try without using the cache
            new_model_runner = ModelRunner(use_cache=False)
            self.assertEqual(new_model_runner.human_name, "")

    def test_runner_from_dict_updates_cache(self):
        test_dict = TEST_RUNNER_DICT.copy()
        with (
            patch.object(ModelRunner, "file_path", new_callable=PropertyMock, return_value="MyPath1") as file_path_mock,
            patch.object(ModelRunner, "_cached_runner_specs", new_callable=dict),
        ):
            # Patch the cached runner specs so that cached runners don't interfere with other test
            model_runner = ModelRunner()
            self.assertEqual(model_runner.human_name, "")

            model_runner.from_dict(test_dict, update_cache=True)
            self.assertEqual(model_runner.human_name, "ModelRunner")
            # Modify the dictionary to change the human name key
            test_dict["human_name"] = "New Model Runner"
            new_model_runner = ModelRunner(use_cache=True)
            self.assertEqual(new_model_runner.human_name, "ModelRunner")
            new_model_runner.from_dict(test_dict, update_cache=True)
            self.assertEqual(new_model_runner.human_name, "New Model Runner")

            test_dict["human_name"] = "Super Duper New Model Runner"
            # Skip the updating the cache
            model_runner.from_dict(test_dict, update_cache=False)
            self.assertEqual(model_runner.human_name, "Super Duper New Model Runner")
            new_model_runner = ModelRunner(use_cache=True)
            self.assertEqual(new_model_runner.human_name, "New Model Runner")

            # Change the file path
            file_path_mock.return_value = "MyPathDifferent"
            new_model_runner = ModelRunner(use_cache=True)
            new_model_runner.from_dict(test_dict)
            # Should NOT use the "MyPath1" cached spec
            self.assertEqual(new_model_runner.human_name, "Super Duper New Model Runner")

    def test_runner_with_none_path_does_not_retrieve_cache(self):
        test_dict = TEST_RUNNER_DICT.copy()
        with (
            patch.object(ModelRunner, "file_path", new_callable=PropertyMock, return_value=""),
            patch.object(ModelRunner, "_cached_runner_specs", new_callable=dict),
        ):
            # Model runner spec is never cached when the file path is None or empty

            model_runner = ModelRunner()
            model_runner.from_dict(test_dict)
            self.assertEqual(model_runner.human_name, "ModelRunner")

            test_dict["human_name"] = "Mega Runner"
            model_runner = ModelRunner()
            model_runner.from_dict(test_dict)
            self.assertNotEqual(model_runner.human_name, "ModelRunner")
