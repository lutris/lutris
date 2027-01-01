"""Base class and utilities for JSON based runners"""

import shlex
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, ClassVar

from lutris.exceptions import MisconfigurationError, MissingGameExecutableError
from lutris.runners.model_validator import DEFAULT_ENTRY_POINT_OPTION, validate_and_raise_on_error
from lutris.runners.runner import Runner, RunnerOptionDict
from lutris.util import flatpak, system
from lutris.util.log import logger

if TYPE_CHECKING:
    from lutris.config import LutrisConfig

FILE_OPTION_TYPES = ["file"]

AppendFunction = Callable[[list[str], Any, dict[str, Any]], None]


def _append_args_string(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    if option_value := config.get(option_key):
        option_arg = option_dict.get("argument")
        if isinstance(option_arg, str) and len(option_arg) > 0:
            arguments.append(option_arg)
        arguments.append(option_value)


def _append_args_number(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    option_value = config.get(option_key)
    if option_value is None:
        return

    string_value = str(option_value)
    if not string_value:
        return
    option_arg = option_dict.get("argument")
    if isinstance(option_arg, str) and len(option_arg) > 0:
        arguments.append(option_arg)
    arguments.append(string_value)


def _append_args_bool(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    value = config.get(option_key)
    option_arg = option_dict.get("argument")
    if value and isinstance(option_arg, str) and len(option_arg) > 0:
        arguments.append(option_arg)


def _append_args_choice(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    value = config.get(option_key)
    if isinstance(value, str) and value == "off":
        return
    if value is not None:
        option_arg = option_dict.get("argument")
        if isinstance(option_arg, str) and len(option_arg) > 0:
            arguments.append(option_arg)
        arguments.append(value)


def _append_args_multi_string(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    str_list = config.get(option_key)
    if not str_list:
        return
    # Convert string values to a single element list
    if not isinstance(str_list, list):
        str_list = [str_list]
    if str_list:
        option_arg = option_dict.get("argument")
        if isinstance(option_arg, str) and len(option_arg) > 0:
            arguments.append(option_arg)
        arguments += str_list


def _append_args_command_line(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    command_line_str = config.get(option_key)
    if not isinstance(command_line_str, str):
        return

    if command_line_list := shlex.split(command_line_str):
        option_arg = option_dict.get("argument")
        if isinstance(option_arg, str) and len(option_arg) > 0:
            arguments.append(option_arg)
        arguments += command_line_list


def _append_args_mapping(arguments: list[str], option_dict: Any, config: dict[str, Any]):
    option_key = option_dict.get("option")
    option_arg = option_dict.get("argument")
    option_value = config.get(option_key)
    if not isinstance(option_value, dict):
        return
    for name, value in option_value.items():
        if isinstance(option_arg, str) and len(option_arg) > 0:
            arguments.append(option_arg)
        arguments.append(f"{name}={value}")


_argument_append_funcs: dict[str, AppendFunction] = {
    # adds arguments from the supplied option dictionary to the arguments list
    "label": lambda _1, _2, _3: None,
    "string": _append_args_string,
    "bool": _append_args_bool,
    "range": _append_args_number,
    "choice": _append_args_choice,
    "choice_with_entry": _append_args_choice,
    "choice_with_search": _append_args_choice,
    "file": _append_args_string,
    "multiple_file": _append_args_multi_string,
    "directory": _append_args_string,
    "mapping": _append_args_mapping,
    "command_line": _append_args_command_line,
}


def append_args(
    arguments: list[str],
    options_dict_list: list[dict[str, Any]],
    config: dict[str, Any],
):
    for option_dict in options_dict_list:
        option_key = option_dict.get("option")
        if option_key not in config:
            continue

        option_type = option_dict.get("type")
        if append_func := _argument_append_funcs.get(str(option_type)):
            append_func(arguments, option_dict, config)
        else:
            raise RuntimeError(f"Unhandled option type {option_dict.get('type')}")


def _to_platform_dict(platforms: Any) -> dict[str, str]:
    """Reads the 'platforms' key, which can be a list of Lutris platform names, or a
    dict mapping each Lutris platform name onto the code the runner uses for it."""
    if isinstance(platforms, dict):
        return {str(name): str(code) for name, code in platforms.items()}
    if isinstance(platforms, list):
        return Runner.to_platform_dict([str(name) for name in platforms])
    raise ValueError(_("Invalid runner Model 'platforms' must be a list or a dict"))


@dataclass(frozen=True)
class ModelRunnerSpec:
    game_options: list[RunnerOptionDict]
    runner_options: list[RunnerOptionDict]
    runner_name: str
    human_name: str
    description: str
    platform_dict: dict[str, str]
    runner_executable: str
    system_options_override: list[RunnerOptionDict]
    entry_point_option: str
    download_url: str | None
    runnable_alone: bool | None
    flatpak_id: str | None
    env: dict[str, str]
    working_dir: str | None

    @classmethod
    def from_dict(_cls, dict_data: dict[str, Any]):
        return ModelRunnerSpec(
            game_options=dict_data.get("game_options", []),
            runner_options=dict_data.get("runner_options", []),
            runner_name=dict_data.get("name", ""),
            human_name=dict_data.get("human_name", ""),
            description=dict_data.get("description", ""),
            platform_dict=_to_platform_dict(dict_data.get("platforms", [])),
            runner_executable=dict_data.get("runner_executable", ""),
            system_options_override=dict_data.get("system_options_override", []),
            entry_point_option=dict_data.get("entry_point_option", DEFAULT_ENTRY_POINT_OPTION),
            download_url=dict_data.get("download_url", ""),
            runnable_alone=dict_data.get("runnable_alone", False),
            flatpak_id=dict_data.get("flatpak_id", ""),
            env=dict_data.get("env", {}),
            working_dir=dict_data.get("working_dir", ""),
        )


class ModelRunner(Runner):
    _cached_runner_specs: ClassVar[dict[str, ModelRunnerSpec]] = {}

    @classmethod
    def get_cached_runner_spec(cls, runner_file_path: str | Path | None) -> ModelRunnerSpec | None:
        if not runner_file_path:
            return None

        runner_path = str(runner_file_path)
        return cls._cached_runner_specs.get(runner_path)

    @classmethod
    def update_cache_spec(cls, runner_file_path: str | Path | None, spec: ModelRunnerSpec) -> bool:
        if not runner_file_path:
            return False
        runner_path = str(runner_file_path)
        cls._cached_runner_specs[runner_path] = spec
        return True

    def __init__(self, config: "LutrisConfig | None" = None, *, use_cache=True):
        """
        Initializes a model runner using a dictionary defintiion

        :param dict_data: Dictionary data to initialize model. It is passed through the model_validator
            to verify it can be used as a valid runner
        :param dict_data: Game config object to passthrough to the base Runner class
        :param use_cache: If a runner has a file path set for it and it is cached,
            then create the new ModelRunner instance using the cached data
        :param update_cache: Update the runner spec cache with the loaded runner
            if it has a file path associated with it
        """
        super().__init__(config)

        if not use_cache:
            return

        file_path = self.file_path
        cached_spec = ModelRunner.get_cached_runner_spec(file_path)
        if cached_spec:
            # Found cached spec so no need to update the cache
            self.from_spec(cached_spec, update_cache=False)

    def from_spec(self, spec: ModelRunnerSpec, update_cache=True):
        if update_cache:
            file_path = self.file_path
            ModelRunner.update_cache_spec(file_path, spec)

        self.game_options = spec.game_options
        self.runner_options = spec.runner_options
        self.runner_name = spec.runner_name
        self.human_name = spec.human_name
        self.description = spec.description
        self.platform_dict = spec.platform_dict
        self.runner_executable = spec.runner_executable
        self.system_options_override = spec.system_options_override
        self.entry_point_option = spec.entry_point_option
        self.download_url = spec.download_url
        self.runnable_alone = spec.runnable_alone
        self.flatpak_id = spec.flatpak_id
        self.env = spec.env
        self.launch_working_dir = spec.working_dir

    def from_dict(self, dict_data: dict[str, Any], update_cache=True):
        if "name" not in dict_data and (file_path := self.file_path) is not None:
            # if the "name" key isn't in the runner definition dict
            # default it to runner file path stem if available
            # A new dict is created in this case to not modify the caller dict
            dict_data = dict_data | {"name": file_path.stem}

        validation_messages = validate_and_raise_on_error(dict_data)

        validation_warnings = [
            f"{warning.key_path}: {warning.message}" for warning in validation_messages.get_warnings()
        ]
        if validation_warnings:
            logger.warning("Runner %s has validation warnings: %s", __name__, "\n".join(validation_warnings))

        # Now load the dictionary into the runner
        self.from_spec(ModelRunnerSpec.from_dict(dict_data), update_cache=update_cache)

    def to_dict(self) -> dict[str, Any]:
        output_dict_data: dict[str, Any] = {}
        output_dict_data["name"] = self.runner_name
        output_dict_data["human_name"] = self.human_name
        output_dict_data["description"] = self.description
        output_dict_data["platforms"] = self.platform_dict
        output_dict_data["runner_executable"] = self.runner_executable
        output_dict_data["runnable_alone"] = self.runnable_alone
        output_dict_data["flatpak_id"] = self.flatpak_id
        output_dict_data["download_url"] = self.download_url
        output_dict_data["entry_point_option"] = self.entry_point_option
        output_dict_data["game_options"] = self.game_options
        output_dict_data["runner_options"] = self.runner_options
        output_dict_data["system_options_override"] = self.system_options_override
        output_dict_data["env"] = self.env
        output_dict_data["working_dir"] = self.launch_working_dir

        return output_dict_data

    def play(self) -> dict[str, Any]:
        """Runs the game"""
        entry_point_value = self.game_config.get(self.entry_point_option, "")

        # Find the type of the entry point option
        entry_point_type = ""
        for game_option in self.game_options:
            if self.entry_point_option == game_option.get("option"):
                entry_point_type = game_option.get("type", "")
                break

        if entry_point_type in FILE_OPTION_TYPES and not system.path_exists(entry_point_value):
            raise MissingGameExecutableError(filename=entry_point_value)

        arguments = self.get_command()

        # Append the runner arguments first, and game arguments afterwards
        append_args(arguments, self.runner_options, self.runner_config)
        append_args(arguments, self.game_options, self.game_config)

        result: dict[str, str | list[str] | dict[str, str]] = {"command": arguments}
        if self.env:
            # Copy env dict to the cached spec env dict from being modified
            result["env"] = dict(self.env)

        if self.launch_working_dir == "runner":
            try:
                result["working_dir"] = str(Path(self.get_executable()).parent)
            except MisconfigurationError as err:
                if flatpak.is_app_installed(self.flatpak_id):
                    logger.error(
                        '%s is installed as a flatpak, working directory cannot be set to the "runner" directory',
                        self.runner_name,
                    )
                else:
                    logger.exception(
                        '%s working directory cannot be set to "runner" directory due to error": %s',
                        self.runner_name,
                        err,
                    )
        return result

    @property
    def file_path(self) -> Path | None:
        """Override to specify file path to the runner definition if applicable"""
        return None


def can_create_runner(runner_class: type[ModelRunner], definition_path: Path) -> bool:
    """Returns True if a runner can be created from its definition file. If it can't,
    this logs why, so a bad definition leaves out just that runner, instead of making
    every list of runners fail."""
    try:
        runner_class()
    except Exception as ex:
        logger.exception("Runner definition %s could not be loaded: %s", definition_path, ex)
        return False
    return True
