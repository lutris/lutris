"""Base module for runners"""

from __future__ import annotations

import os
import shutil
import signal
import time
from collections.abc import Callable, Iterable
from gettext import gettext as _
from typing import TYPE_CHECKING, Any, TypeAlias, cast

from lutris import runtime, settings
from lutris.api import (
    format_runner_version,
    get_default_runner_version_info,
    get_runner_build_runtime,
    get_runner_version_from_cache,
    has_version_architecture,
    is_versioned_runner_build,
)
from lutris.config import LutrisConfig
from lutris.database.games import get_game_by_field
from lutris.exceptions import MisconfigurationError, MissingExecutableError, UnavailableLibrariesError
from lutris.monitored_command import MonitoredCommand
from lutris.runners import NonInstallableRunnerError, RunnerInstallationError
from lutris.util import flatpak, shared_libraries, strings, system
from lutris.util.extract import ExtractError, extract_archive
from lutris.util.files import (
    INSTALL_SECTION,
    FileChange,
    compare_file_lists,
    get_file_list,
    read_file_list,
    write_file_list,
)
from lutris.util.graphics.gpu import get_gpus
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import logger
from lutris.util.process import Process
from lutris.util.steam_runtime import (
    Runtime,
    can_start_runtime_container,
    get_runtime_command,
    get_runtime_env,
    is_runtime_available,
    parse_runtime,
)

if TYPE_CHECKING:
    from lutris.api import RunnerVersionDict
    from lutris.config import GameConfigDict, LaunchConfigDict, RunnerConfigDict, SystemConfigDict
    from lutris.game import Game
    from lutris.gui.dialogs.delegates import InstallUIDelegate
    from lutris.installer.installer import LutrisInstaller
    from lutris.installer.interpreter import ScriptInterpreter


GamePlayInfoDict: TypeAlias = dict[str, Any]
RunnerOptionDict: TypeAlias = dict[str, Any]
RunDataDict: TypeAlias = dict[str, Any]

LEGACY_BACKUP_SUFFIX = ".backup-"
# The list of the files of a build, written in its folder when it is installed
INSTALL_FILE_LIST = ".lutris-files.json"
LEGACY_BACKUP_TIME_FORMAT = "%Y%m%d-%H%M%S"


def kill_processes(sig: int, pids: Iterable[int]) -> None:
    """Sends a signal to a process list, logging errors without stopping."""
    for pid in pids:
        try:
            os.kill(int(pid), sig)
        except ProcessLookupError as ex:
            logger.debug("Failed to kill game process: %s", ex)
        except PermissionError:
            logger.debug("Permission to kill process %s denied", pid)


class Runner:  # pylint: disable=too-many-public-methods
    """Generic runner (base class for other runners)."""

    multiple_versions = False
    platform_dict: dict[str, str] = {}
    runnable_alone = False
    game_options = []
    runner_options = []
    system_options_override = []
    context_menu_entries = []
    require_libs = []
    runner_executable = None
    entry_point_option = "main_file"
    download_url = None
    arch = None  # If the runner is only available for an architecture that isn't x86_64
    flatpak_id = None
    runner_name: str = ""
    human_name = ""
    description = ""
    default_runtime = Runtime.HOST
    # The runtime of the builds installed in versioned folders, when the API has nothing to say about one
    versioned_build_runtime = Runtime.STEAMRT4
    # The folders of the runner directory Lutris downloads to that aren't part of a build: every build uses them
    shared_folders: tuple[str, ...] = ()
    supports_container_runtime = True

    def __init__(self, config: LutrisConfig | None = None):
        """Initialize runner."""
        if config:
            self.has_explicit_config = True
            self._config = config
            self.game_data = get_game_by_field(config.game_config_id, "configpath") or {}
        else:
            self.has_explicit_config = False
            self._config = None
            self.game_data = {}

    def __lt__(self, other: "Runner") -> bool:
        return bool(self.name < other.name)

    @property
    def name(self) -> str:
        return self.runner_name or self.__class__.__name__

    @property
    def runner_executable_path(self) -> str:
        if not self.runner_executable:
            return ""
        return os.path.join(self.runner_name, self.runner_executable) if self.runner_name else self.runner_executable

    @property
    def directory(self) -> str:
        return os.path.join(settings.RUNNER_DIR, self.name)

    def get_installed_versions(self) -> list[str]:
        """Return the builds installed in their own folder of the runner directory. Like
        Wine versions, these folders are named after the version and its architecture."""
        if not os.path.isdir(self.directory):
            return []
        return sorted(
            (
                name
                for name in os.listdir(self.directory)
                if has_version_architecture(name) and os.path.isdir(os.path.join(self.directory, name))
            ),
            key=strings.parse_version,
        )

    def get_current_version(self) -> str | None:
        """Return the installed build to use: the default one if it's installed, or the
        most recent of the installed ones. None if no build has its own folder."""
        installed_versions = self.get_installed_versions()
        if not installed_versions:
            return None
        default_version_info = get_runner_version_from_cache(self.name, None)
        if default_version_info:
            default_version = format_runner_version(default_version_info)
            if default_version in installed_versions:
                return default_version
        return installed_versions[-1]

    def get_legacy_path(self, path: str) -> str:
        """Return the absolute path of a file of a build installed straight into
        the runners directory; 'path' is relative to the runners directory."""
        return os.path.join(settings.RUNNER_DIR, path)

    def get_versioned_path(self, path: str, version: str) -> str:
        """Return the absolute path of a file of a build installed in its own folder; 'path'
        is relative to the runners directory, and starts with the top level folder of the
        runner archive, which isn't kept in versioned folders."""
        _archive_folder, separator, path_in_build = path.partition(os.sep)
        return os.path.join(self.directory, version, path_in_build if separator else path)

    def resolve_runner_path(self, path: str) -> str:
        """Return the absolute path of a runner file, in the build Lutris should use;
        'path' is relative to the runners directory."""
        version = self.get_current_version()
        if version:
            return self.get_versioned_path(path, version)
        return self.get_legacy_path(path)

    def get_build_dir(self) -> str | None:
        """Return the folder of the build installed by Lutris that is in use, or None when
        the runner uses something else (a custom executable, a Flatpak...)."""
        try:
            executable = self.get_executable()
        except MisconfigurationError:
            return None
        return os.path.dirname(executable) if system.path_contains(self.directory, executable) else None

    def get_build_dirs(self) -> list[str]:
        """Return the folders of the builds installed in their own folder"""
        return [os.path.join(self.directory, version) for version in self.get_installed_versions()]

    def write_install_file_list(self, build_dir: str) -> None:
        """Record the files of a build that was just installed, so that files added or
        modified in its folder later can be told apart from it. Builds can come with
        their file list, which is then the one to go by."""
        if read_file_list(os.path.join(build_dir, INSTALL_FILE_LIST), INSTALL_SECTION) is not None:
            return
        try:
            write_file_list(
                os.path.join(build_dir, INSTALL_FILE_LIST), INSTALL_SECTION, build_dir, (INSTALL_FILE_LIST,)
            )
        except OSError as ex:
            logger.warning("Failed to write the file list of %s: %s", build_dir, ex)

    def get_files_changed_since_install(self, build_dir: str) -> list[str]:
        """Return the files added to a build folder or modified in it since the build was
        installed. Build folders only hold the build, so there shouldn't be any: these are
        files the runner should keep elsewhere, and they are lost when the build is deleted."""
        installed_files = read_file_list(os.path.join(build_dir, INSTALL_FILE_LIST), INSTALL_SECTION)
        if installed_files is None:
            return []
        changes = compare_file_lists(installed_files, get_file_list(build_dir, (INSTALL_FILE_LIST,)))
        return sorted(changes[FileChange.ADDED] + changes[FileChange.MODIFIED])

    def log_files_changed_since_install(self, build_dir: str) -> None:
        changed_files = self.get_files_changed_since_install(build_dir)
        if changed_files:
            logger.warning(
                "%s was changed since it was installed, the %s runner keeps files in its build folder: %s",
                build_dir,
                self.name,
                ", ".join(changed_files),
            )

    def get_legacy_user_files(self) -> dict[str, str]:
        """Return the user files (configuration, saves, BIOS...) that older versions of Lutris
        kept in the runner directory, as paths relative to it, mapped to where they belong now.

        The runner directory only holds builds: it is deleted on updates and uninstalls, so
        runners must keep user files elsewhere."""
        return {}

    def migrate_legacy_user_files(self) -> None:
        """Move the user files older versions of Lutris kept in the runner directory to
        where they belong now; see get_legacy_user_files()."""
        for name, destination in self.get_legacy_user_files().items():
            source = os.path.join(self.directory, name)
            if not os.path.lexists(source):
                continue
            logger.info("Moving %s out of the %s runner directory, to %s", name, self.name, destination)
            try:
                system.move_without_overwriting(source, destination)
            except OSError as ex:
                logger.error("Failed to move %s to %s: %s", source, destination, ex)

    def has_legacy_install(self) -> bool:
        """True if a build is installed straight into the runners directory, as was
        done before builds had their own folder."""
        return bool(self.runner_executable_path) and os.path.isfile(self.get_legacy_path(self.runner_executable_path))

    @property
    def config(self) -> LutrisConfig:
        if not self._config:
            self._config = LutrisConfig(runner_slug=self.name)
        return self._config

    @config.setter
    def config(self, new_config: LutrisConfig) -> None:
        self._config = new_config
        self.has_explicit_config = new_config is not None

    @property
    def game_config(self) -> GameConfigDict:
        """Return the cascaded game config as a dict."""
        return self.config.game_config

    @property
    def runner_config(self) -> RunnerConfigDict:
        """Return the cascaded runner config as a dict."""
        return self.config.runner_config

    @property
    def system_config(self) -> SystemConfigDict:
        """Return the cascaded system config as a dict."""
        return self.config.system_config

    @property
    def default_path(self) -> str | None:
        """Return the default path where games are installed."""
        return cast(str, self.system_config.get("game_path"))

    @property
    def game_path(self) -> str:
        """Return the directory where the game is installed."""
        game_path = self.game_data.get("directory")
        if game_path:
            return cast(str, os.path.expanduser(game_path))  # expanduser just in case!

        if self.has_explicit_config:
            # Default to the directory where the entry point is located.
            entry_point = self.game_config.get(self.entry_point_option)
            if entry_point:
                return os.path.dirname(cast(str, os.path.expanduser(entry_point)))
        return ""

    def resolve_game_path(self) -> str:
        """Returns the path where the game is found; if game_path does not
        provide a path, this may try to resolve the path by runner-specific means,
        which can find things like /usr/games when applicable."""
        return self.game_path

    @property
    def has_working_dir(self) -> bool:
        """True a game-specific working-dir is available. If false, you'll wind
        up with the user's home directory."""
        return bool(self.game_path)

    @property
    def working_dir(self) -> str:
        """Return the working directory to use when running the game."""
        return self.game_path or os.path.expanduser("~/")

    @property
    def shader_cache_dir(self) -> str:
        """Return the cache directory for this runner to use. We create
        this if it does not exist."""
        path = os.path.join(settings.SHADER_CACHE_DIR, self.name)
        if not os.path.isdir(path):
            os.mkdir(path)
        return path

    @property
    def nvidia_shader_cache_path(self) -> str:
        """The path to place in __GL_SHADER_DISK_CACHE_PATH; NVidia
        will place its cache cache in a subdirectory here."""
        return self.shader_cache_dir

    @property
    def discord_client_id(self) -> str | None:
        if self.game_data.get("discord_client_id"):
            return cast(str, self.game_data.get("discord_client_id"))
        return None

    @staticmethod
    def to_platform_dict(platform_list: list[str]) -> dict[str, str]:
        """
        Convert a platform list to a dictionary
        """
        return {platform: platform for platform in platform_list}

    def get_platform(self) -> str:
        """
        Retrieve the Lutris Platform name from the keys of the platform dictionary
        """
        if not self.platform_dict:
            return ""
        selected_runner_platform = self.game_config.get("platform")
        for lutris_platform, runner_platform in self.platform_dict.items():
            if selected_runner_platform == runner_platform:
                return lutris_platform
        return next(iter(self.platform_dict.keys()))

    @property
    def are_options_loaded(self) -> bool:
        """True if the runner's options can be shown without waiting for anything slow,
        like searching the disk. If this is false, call reload_options() on a worker
        thread before showing them."""
        return True

    def reload_options(self) -> bool:
        """Reloads whatever the runner's options are built from that can change outside
        of Lutris, and returns True if that changed anything. This may be slow, so it
        should be called on a worker thread."""
        return False

    def get_runner_options(self) -> list[RunnerOptionDict]:
        runner_options = self.runner_options[:]
        if self.runner_executable:
            runner_options.append(
                {
                    "option": "runner_executable",
                    "type": "file",
                    "label": _("Custom executable for the runner"),
                    "advanced": True,
                }
            )

        return runner_options

    def play(self) -> dict[str, Any]:
        """Return the information needed to launch the game: at minimum a 'command' key
        with the command list. Subclasses must override this."""
        raise NotImplementedError(f"Runner: {self} doesn't have a play method.")

    def get_executable(self) -> str:
        if "runner_executable" in self.runner_config:
            runner_executable: str = self.runner_config["runner_executable"]
            if os.path.isfile(runner_executable):
                return runner_executable
        if not self.runner_executable_path:
            raise MisconfigurationError("runner_executable not set for {}".format(self.name))

        exe = self.resolve_runner_path(self.runner_executable_path)
        if not os.path.isfile(exe):
            raise MissingExecutableError(_("The executable '%s' could not be found.") % exe)
        return exe

    def get_command(self) -> list[str]:
        """Returns the command line to run the runner itself; generally a game
        will be appended to this by play()."""
        try:
            exe = self.get_executable()
            if not system.path_exists(exe):
                raise MissingExecutableError(_("The executable '%s' could not be found.") % exe)
            command = [exe]
        except MisconfigurationError:
            if flatpak.is_app_installed(self.flatpak_id):
                return flatpak.get_run_command(cast(str, self.flatpak_id))

            raise

        return command

    def get_env(self, os_env: bool = False, disable_runtime: bool = False) -> dict[str, str]:
        """Return environment variables used for a game."""
        env = {}
        if os_env:
            env = system.get_environment()

        # Steam compatibility
        if os.environ.get("SteamAppId"):
            logger.info("Game launched from steam (AppId: %s)", os.environ["SteamAppId"])
            env["LC_ALL"] = ""

        # Set correct LC_ALL depending on user settings
        locale = self.system_config.get("locale")
        if locale:
            env["LC_ALL"] = locale

        # By default, we'll set NVidia's shader disk cache to be
        # per-game, so it overflows less readily.
        env["__GL_SHADER_DISK_CACHE"] = "1"
        env["__GL_SHADER_DISK_CACHE_PATH"] = self.nvidia_shader_cache_path

        # Override SDL2 controller configuration
        sdl_gamecontrollerconfig = self.system_config.get("sdl_gamecontrollerconfig")
        if sdl_gamecontrollerconfig:
            path = os.path.expanduser(sdl_gamecontrollerconfig)
            if system.path_exists(path):
                with open(path, "r", encoding="utf-8") as controllerdb_file:
                    sdl_gamecontrollerconfig = controllerdb_file.read()
            env["SDL_GAMECONTROLLERCONFIG"] = sdl_gamecontrollerconfig

        # Set monitor to use for SDL 1 games
        sdl_video_fullscreen = self.system_config.get("sdl_video_fullscreen")
        if sdl_video_fullscreen and sdl_video_fullscreen != "off":
            env["SDL_VIDEO_FULLSCREEN_DISPLAY"] = sdl_video_fullscreen

        gpus = get_gpus()
        if len(gpus) > 1 and self.system_config.get("gpu") in gpus:
            gpu = gpus[self.system_config["gpu"]]
            if gpu.driver == "nvidia":
                env["DRI_PRIME"] = "1"
                env["__NV_PRIME_RENDER_OFFLOAD"] = "1"
                env["__GLX_VENDOR_LIBRARY_NAME"] = "nvidia"
                env["__VK_LAYER_NV_optimus"] = "NVIDIA_only"
            else:
                env["DRI_PRIME"] = gpu.pci_id
            env["VK_ICD_FILENAMES"] = gpu.icd_files  # Deprecated
            env["VK_DRIVER_FILES"] = gpu.icd_files  # Current form

            # To classify for multiple GPUs with the same vendorID:deviceID
            if hasattr(gpu, "device_uuid") and gpu.device_uuid:
                env["DXVK_FILTER_DEVICE_UUID"] = gpu.device_uuid

        # Set PulseAudio latency to 60ms
        if self.system_config.get("pulse_latency"):
            env["PULSE_LATENCY_MSEC"] = "60"

        runtime_ld_library_path = None

        if not disable_runtime and self.use_runtime():
            runtime_env = self.get_runtime_env()
            runtime_ld_library_path = runtime_env.get("LD_LIBRARY_PATH")

        if runtime_ld_library_path:
            ld_library_path = env.get("LD_LIBRARY_PATH")
            env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [runtime_ld_library_path, ld_library_path]))

        # Apply user overrides at the end
        env.update(self.system_config.get("env") or {})

        return env

    def finish_env(self, env: dict[str, str], game: Game | None = None) -> None:
        """This is called by the Game after setting up the environment to allow the runner
        to make final adjustments, which may be based on the environment so far.

        'game' is None when the runner is launched standalone (get_run_data), in which
        case there is no game context to derive settings from."""
        return None

    def get_runtime_env(self) -> dict[str, str]:
        """Return runtime environment variables.

        This method may be overridden in runner classes.
        (Notably for Lutris wine builds)

        Returns:
            dict

        """
        return runtime.get_env(prefer_system_libs=self.system_config.get("prefer_system_libs", True))

    def apply_launch_config(self, gameplay_info: GamePlayInfoDict, launch_config: LaunchConfigDict) -> None:
        """Updates the gameplay_info to reflect a launch_config section. Called only
        if a non-default config is chosen."""
        gameplay_info["command"] = self.get_launch_config_command(gameplay_info, launch_config)

        config_working_dir = self.get_launch_config_working_dir(launch_config)

        if config_working_dir:
            gameplay_info["working_dir"] = config_working_dir

    def get_launch_config_command(self, gameplay_info: GamePlayInfoDict, launch_config: LaunchConfigDict) -> list[str]:
        """Generates a new command for the gameplay_info, to implement the launch_config.
        Returns a new list of strings; the caller can modify it further.

        If launch_config has no command, this builds one from the gameplay_info command
        and the 'exe' value in the launch_config.

        Runners override this when required to control the command used."""

        if "command" in launch_config:
            command = strings.split_arguments(launch_config["command"])
        else:
            command = self.get_command()

        exe = self.get_launch_config_exe(launch_config)
        if exe:
            command.append(exe)

        if args := launch_config.get("args"):
            command += strings.split_arguments(args)
        if append_args := gameplay_info.get("append_args"):
            command += append_args

        return command

    def get_launch_config_exe(self, launch_config: LaunchConfigDict) -> str:
        """Locates the "exe" of the launch config, or returns "" if it has none.

        If get_launch_config_exe_base_dir() gives a directory, a relative "exe" is
        resolved against it, so an absolute path results. Otherwise the "exe" stays
        relative to the directory the game runs in; if it appears to be relative to
        the game's working_dir, this will try to adjust it to be relative to the
        config's instead.
        """
        exe: str = launch_config.get("exe") or ""
        if not exe:
            return ""

        exe = os.path.expanduser(exe)  # just in case!
        exe_base_dir = self.get_launch_config_exe_base_dir(launch_config)
        if exe_base_dir or os.path.isabs(exe):
            return self.resolve_config_path(exe, exe_base_dir)

        config_working_dir = self.get_launch_config_working_dir(launch_config)
        if config_working_dir:
            relative = self._get_game_relative_launch_config_exe(exe, config_working_dir)
            if relative:
                return relative

        return exe

    def _get_game_relative_launch_config_exe(self, exe: str, config_working_dir: str) -> str | None:
        """If a relative "exe" is found relative to the game's working_dir but not the
        config's, this returns it relative to the config's working_dir instead. This
        returns None if the "exe" should be left as it is."""
        exe_from_config = self.resolve_config_path(exe, config_working_dir)
        exe_from_game = self.resolve_config_path(exe)

        if os.path.exists(exe_from_game) and not os.path.exists(exe_from_config):
            relative = os.path.relpath(exe_from_game, start=config_working_dir)
            if not relative.startswith("../"):
                return relative

        return None

    def get_launch_config_exe_base_dir(self, launch_config: LaunchConfigDict) -> str | None:
        """Returns the directory to resolve a relative "exe" in the launch config against,
        or None to leave it relative to the directory the game runs in. Runners override
        this to change where get_launch_config_exe() and get_launch_config_exe_dir() look."""
        return None

    def get_launch_config_working_dir(self, launch_config: LaunchConfigDict) -> str | None:
        """Extracts the "working_dir" from the config, and resolves this relative
        to the game's working directory, so that an absolute path results.

        This returns None if no working_dir is present, or if it found to be missing.
        """
        config_working_dir = launch_config.get("working_dir")
        if config_working_dir:
            config_working_dir = self.resolve_config_path(config_working_dir)
            if os.path.isdir(config_working_dir):
                return config_working_dir

        return None

    def get_launch_config_exe_dir(self, launch_config: LaunchConfigDict) -> str:
        """Returns the directory a relative "exe" in the launch config is found in
        when the game runs, such as for completing a relative path for display.
        A relative "exe" joined to this directory names the same file that
        get_launch_config_exe() does, so saving that absolute path changes nothing.

        That's the directory from get_launch_config_exe_base_dir() if there is one, and
        otherwise the directory the game runs in: the config's working directory if
        it has one, and the game's own if not. But if get_launch_config_exe() finds
        the "exe" relative to the game's working directory instead, so does this."""
        exe_base_dir = self.get_launch_config_exe_base_dir(launch_config)
        if exe_base_dir:
            return exe_base_dir

        config_working_dir = self.get_launch_config_working_dir(launch_config)
        if config_working_dir:
            exe = os.path.expanduser(launch_config.get("exe") or "")
            if exe and not os.path.isabs(exe) and self._get_game_relative_launch_config_exe(exe, config_working_dir):
                return self.working_dir
            return config_working_dir

        return self.working_dir

    def resolve_config_path(self, path: str, relative_to: str | None = None) -> str:
        """Interpret a path taken from the launch_config relative to
        a working directory, using the game's working_dir if that is omitted,
        and expanding the '~' if we get one.

        This is provided as a method so the WINE runner can try to convert
        Windows-style paths to usable paths.
        """
        path = os.path.expanduser(path)

        if not os.path.isabs(path):
            if not relative_to:
                relative_to = self.working_dir

            if relative_to:
                return os.path.join(relative_to, path)

        return path

    def attach_log_handlers(self, monitored_command: MonitoredCommand, game: "Game") -> None:
        """Hook for runners to install extra log handlers on the game's
        MonitoredCommand just before it starts. The default implementation
        does nothing; subclasses may append callables to
        monitored_command.log_handlers (e.g. to parse runner-specific output
        and update game.launch_status)."""

    def validate_game(self) -> None:
        """Validate the game configuration without changing system state.

        This runs before :meth:`prelaunch`, so runners can reject an invalid
        configuration before prelaunch actions create or modify files.
        """

    def prelaunch(self) -> None:
        """Run actions before running the game, override this method in runners; raise an
        exception if prelaunch fails, and it will be reported to the user, and
        then the game won't start."""
        available_libs = set()
        for lib in set(self.require_libs):
            if lib in LINUX_SYSTEM.shared_libraries:
                if self.arch:
                    if self.arch in [_lib.arch for _lib in LINUX_SYSTEM.shared_libraries[lib]]:
                        available_libs.add(lib)
                else:
                    available_libs.add(lib)
        unavailable_libs = set(self.require_libs) - available_libs
        if unavailable_libs:
            raise UnavailableLibrariesError(unavailable_libs, self.arch)

    def get_version(self, use_default: bool = True) -> str | None:
        return None

    def get_run_data(self) -> RunDataDict:
        """Return dict with command (exe & args list) and env vars (dict).

        Reimplement in derived runner if need be."""
        return {"command": self.get_command(), "env": self.get_env()}

    def run(self, ui_delegate: InstallUIDelegate) -> None:
        """Run the runner alone."""
        if not self.runnable_alone:
            return
        if not self.is_installed(suppress_allowed=False):
            if not self.install_dialog(ui_delegate):
                logger.info("Runner install cancelled")
                return

        command_data = self.get_run_data()
        command: list[str] = command_data.get("command")
        env = (command_data.get("env") or {}).copy()
        # A build made for a runtime needs it, with or without a game
        runtime = self.get_runtime()
        if runtime.is_container:
            command = get_runtime_command(runtime, command, self.get_library_paths())
            env.update(get_runtime_env(runtime))

        self.prelaunch()

        command_runner = MonitoredCommand(command, runner=self, env=env)
        command_runner.start()

    def get_runtime(self) -> Runtime:
        """Return the runtime the runner's games should run in. Unless one is set in the
        configuration, this is the runtime the installed build of the runner is made for."""
        if not self.supports_container_runtime:
            return Runtime.HOST
        configured_runtime = parse_runtime(self.system_config.get("runtime"))
        selected_runtime = configured_runtime
        if configured_runtime == Runtime.AUTO:
            selected_runtime = self.get_build_runtime()
        if selected_runtime.is_container and not is_runtime_available():
            logger.warning("umu is not available to run %s in the %s runtime", self.name, selected_runtime.value)
            return Runtime.HOST
        # A runtime the user chose is used regardless, but the automatic choice must work
        if configured_runtime == Runtime.AUTO and selected_runtime.is_container and not can_start_runtime_container():
            return Runtime.HOST
        return selected_runtime

    def install_libraries(self) -> None:
        """Download the additional libraries the game is configured to use, if they
        aren't there yet; raises LibraryDownloadError if that fails."""
        if self.supports_container_runtime:
            shared_libraries.install_libraries(self.system_config.get("libraries"))

    def get_library_paths(self) -> list[str]:
        """Return the folders of the additional libraries the game is configured to use."""
        if not self.supports_container_runtime:
            return []
        return shared_libraries.get_library_paths(self.system_config.get("libraries"))

    def get_build_runtime(self) -> Runtime:
        """Return the runtime the installed build of the runner is made for."""
        version = self.get_current_version()
        if not version or self.runner_config.get("runner_executable"):
            return self.default_runtime
        version_info = get_runner_version_from_cache(self.name, version)
        # Only the builds made for a runtime have their own folder, so what the API says
        # about a host build of the same version doesn't apply.
        if version_info and is_versioned_runner_build(version_info):
            return get_runner_build_runtime(version_info)
        return self.versioned_build_runtime

    def use_runtime(self) -> bool:
        if runtime.RUNTIME_DISABLED:
            logger.info("Runtime disabled by environment")
            return False
        if self.system_config.get("disable_runtime"):
            logger.info("Runtime disabled by system configuration")
            return False
        if self.get_runtime().is_container:
            return False
        return True

    def filter_game_pids(self, candidate_pids: Iterable[int], game_uuid: str, game_folder: str) -> set[int]:
        """Checks the pids given and returns a set containing only those that are part of the running game,
        identified by its UUID and directory."""
        folder_pids = set()
        gamescope_pids = set()
        has_gamescope = self.system_config.get("gamescope")

        for pid in candidate_pids:
            proc = Process(pid)
            cmdline = proc.cmdline or ""
            # pressure-vessel: This could potentially pick up PIDs not started by lutris?
            if game_folder in cmdline:
                folder_pids.add(pid)
            # Include gamescope-related processes when gamescope is enabled
            if has_gamescope and (proc.name or "").startswith("gamescope"):
                gamescope_pids.add(pid)

        uuid_pids = set(pid for pid in candidate_pids if Process(pid).environ.get("LUTRIS_GAME_UUID") == game_uuid)

        return (folder_pids & uuid_pids) | gamescope_pids

    def install_dialog(self, ui_delegate: InstallUIDelegate) -> bool:
        """Ask the user if they want to install the runner.

        Return success of runner installation.
        """

        if ui_delegate.show_install_yesno_inquiry(
            question=_("The required runner is not installed.\nDo you wish to install it now?"),
            title=_("Required runner unavailable"),
        ):
            version = self.get_version(use_default=False)
            self.install(ui_delegate, version=version)
            return self.is_installed(suppress_allowed=False)
        return False

    def is_installed(self, flatpak_allowed: bool = True, suppress_allowed: bool = True, **kwargs) -> bool:
        """Return whether the runner is installed.

        If flatpak_allowed is True (the default), a runner that provides a flatpak_id will
        fall back to checking whether that Flatpak app is installed when check_installed()
        returns False.

        If suppress_allowed is True (the default), a runner that has been suppressed by the user
        is treated as not installed. Pass suppress_allowed=False to check only whether the runner
        is physically present on the system.

        Subclasses should override check_installed() for runner-specific detection logic
        rather than overriding this method directly. Any extra keyword arguments are forwarded
        to check_installed()."""
        if suppress_allowed and self.is_suppressed():
            return False
        if self.check_installed(**kwargs):
            return True
        return bool(flatpak_allowed and self.flatpak_id and flatpak.is_app_installed(self.flatpak_id))

    def check_installed(self, **kwargs) -> bool:
        """Return whether the runner is physically present on the system.

        Some runners are not installed by Lutris but are provided by the system or installed
        externally (e.g. the Flatpak runner, the Linux runner, or Wine from system packages).
        Subclasses should override this method to detect such installations. This is called by
        is_installed() which handles the suppress_allowed and flatpak_allowed flags."""
        try:
            exe = self.get_executable()
            return system.path_exists(exe)
        except MisconfigurationError:
            return False

    def is_installed_for(self, interpreter: ScriptInterpreter) -> bool:
        """Returns whether the runner is installed. Specific runners can extract additional
        script settings, to determine more precisely what must be installed."""
        return self.is_installed(suppress_allowed=False)

    def get_installer_runner_version(self, installer: LutrisInstaller, use_runner_config: bool = True) -> str | None:
        return None

    def adjust_installer_runner_config(self, installer_runner_config: dict[str, Any]) -> None:
        """This is called during installation to let to run fix up in the runner's section of
        the confliguration before it is saved. This method should modify the dict given."""
        return None

    def get_runner_version(self, version: str | None = None) -> RunnerVersionDict | None:
        """Get the appropriate version for a runner, as with get_default_runner_version(),
        but this method allows the runner to apply its configuration."""
        return get_default_runner_version_info(self.name, version)

    def get_downloadable_version(self, version: str | None = None) -> RunnerVersionDict:
        """Return the description of a version of the runner Lutris can download,
        the default one unless a version is given."""
        runner_version_info = self.get_runner_version(version)
        if not runner_version_info:
            raise RunnerInstallationError(_("Failed to retrieve {} ({}) information").format(self.name, version))

        if "url" not in runner_version_info:
            if version:
                raise RunnerInstallationError(
                    _("The '%s' version of the '%s' runner can't be downloaded." % (version, self.name))
                )
            else:
                raise RunnerInstallationError(_("The the '%s' runner can't be downloaded." % self.name))
        return runner_version_info

    def supports_version_install(self) -> bool:
        """Indicates if the runner supports installing or uninstalling a specific version"""
        return False

    def follows_default_version(self) -> bool:
        """True if Lutris keeps the runner at its default version. This isn't the case
        when the versions to install are the user's choice."""
        return not self.supports_version_install()

    def install(
        self,
        install_ui_delegate: InstallUIDelegate,
        version: str | None = None,
        callback: Callable[[], None] | None = None,
    ) -> None:
        """Install runner using package management systems. Runners that install
        something else than builds of themselves by version override this."""
        self.install_build(install_ui_delegate, version, callback)

    def install_build(
        self,
        install_ui_delegate: InstallUIDelegate,
        version: str | None = None,
        callback: Callable[[], None] | None = None,
    ) -> None:
        """Download a build of the runner, the default one unless a version is given,
        and extract it where it belongs."""
        logger.debug(
            "Installing %s (version=%s, callback=%s)",
            self.name,
            version,
            callback,
        )
        if not self.can_install():
            raise NonInstallableRunnerError(_("%s installation is not handled by Lutris.") % self.human_name)
        opts = {"install_ui_delegate": install_ui_delegate, "callback": callback}
        if self.download_url:
            opts["dest"] = self.directory
            return self.download_and_extract(self.download_url, **opts)
        runner_version_info = self.get_downloadable_version(version)

        build_dir = None
        if is_versioned_runner_build(runner_version_info):
            build_dir = os.path.join(self.directory, format_runner_version(runner_version_info))
            opts["merge_single"] = True
            opts["dest"] = build_dir

        if "wine" in self.name:
            opts["merge_single"] = True
            opts["dest"] = os.path.join(self.directory, format_runner_version(runner_version_info))

        if self.name == "supermodel" and not build_dir:
            opts["merge_single"] = True
            opts["dest"] = os.path.join(settings.RUNNER_DIR, "supermodel")

        url: str = runner_version_info["url"]
        self.download_and_extract(url, **opts)
        if build_dir and os.path.isdir(build_dir):
            self.write_install_file_list(build_dir)

    def get_available_update(self) -> RunnerVersionDict | None:
        """Return the default build of the runner if Lutris should replace the installed
        one with it, or None when there's nothing to update. Updates are offered for
        builds installed in their own folder; older installs are migrated to one."""
        if not self.follows_default_version() or self.runner_config.get("runner_executable"):
            return None
        version_info = get_runner_version_from_cache(self.name, None)
        if not version_info or "url" not in version_info or not is_versioned_runner_build(version_info):
            return None
        installed_versions = self.get_installed_versions()
        if format_runner_version(version_info) in installed_versions:
            return None
        if not installed_versions and not self.has_legacy_install():
            return None
        return version_info

    def update(self, install_ui_delegate: InstallUIDelegate, backup_legacy: bool = True) -> str | None:
        """Install the default build of the runner in its own folder, then take the build
        installed straight into the runners directory out of the way, if there's one.

        Returns the path of the backup of the older install, if one was made."""
        version_info = self.get_available_update()
        if not version_info:
            logger.info("No update available for %s", self.name)
            return None
        version = format_runner_version(version_info)
        logger.info("Updating %s to %s", self.name, version)
        for build_dir in self.get_build_dirs():
            # The new build doesn't get what the runner kept in the builds it replaces
            self.log_files_changed_since_install(build_dir)
        self.install_build(install_ui_delegate, version=str(version_info["version"]))
        if version not in self.get_installed_versions():
            raise RunnerInstallationError(_("Failed to update {} to {}").format(self.human_name, version))
        return self.retire_legacy_install(backup=backup_legacy)

    def retire_legacy_install(self, backup: bool = True) -> str | None:
        """Move everything but the versioned builds and the folders they share out of
        the runner directory, as it may hold configuration or saves along with the old
        build. This is kept next to the runner directory as a backup, or sent to the trash.

        Returns the path of the backup, if one was made."""
        self.migrate_legacy_user_files()
        kept_names = (*self.get_installed_versions(), *self.shared_folders)
        legacy_names = (
            [name for name in os.listdir(self.directory) if name not in kept_names]
            if os.path.isdir(self.directory)
            else []
        )
        if not legacy_names:
            return None
        backup_path = self.directory + LEGACY_BACKUP_SUFFIX + time.strftime(LEGACY_BACKUP_TIME_FORMAT)
        os.makedirs(backup_path)
        for name in legacy_names:
            shutil.move(os.path.join(self.directory, name), os.path.join(backup_path, name))
        if backup:
            logger.info("Previous install of %s kept in %s", self.name, backup_path)
            return backup_path
        logger.info("Trashing the previous install of %s", self.name)
        system.remove_folder(backup_path)
        return None

    def download_and_extract(self, url: str, **opts: Any) -> None:
        dest = opts.get("dest")
        install_ui_delegate = opts["install_ui_delegate"]
        merge_single = opts.get("merge_single", False)
        callback = opts.get("callback")
        tarball_filename = os.path.basename(url)
        runner_archive = os.path.join(settings.CACHE_DIR, tarball_filename)
        if not dest:
            dest = settings.RUNNER_DIR

        download_successful = install_ui_delegate.download_install_file(url, runner_archive)
        if download_successful:
            self.extract(archive=runner_archive, dest=dest, merge_single=merge_single, callback=callback)
        else:
            logger.info("Download canceled by the user.")

    def extract(
        self, archive: str, dest: str, merge_single: bool = False, callback: Callable[[], None] | None = None
    ) -> None:
        if not system.path_exists(archive, exclude_empty=True):
            raise RunnerInstallationError(_("Failed to extract {}").format(archive))
        try:
            extract_archive(archive, dest, merge_single=merge_single)
        except ExtractError as ex:
            logger.error("Failed to extract the archive %s file may be corrupt", archive)
            raise RunnerInstallationError(_("Failed to extract {}: {}").format(archive, ex)) from ex
        os.remove(archive)

        if self.name == "wine":
            logger.debug("Clearing wine version cache")
            from lutris.util.wine.wine import clear_wine_version_cache

            clear_wine_version_cache()

        if self.runner_executable_path:
            runner_executable = self.resolve_runner_path(self.runner_executable_path)
            if os.path.isfile(runner_executable):
                system.make_executable(runner_executable)

        if callback:
            callback()

    def remove_game_data(self, app_id: str | None = None, game_path: str | None = None) -> None:
        if game_path:
            system.remove_folder(game_path)

    @property
    def suppressed_by_default(self) -> bool:
        """Whether an externally-installed runner is hidden until the user reveals it.
        Runners that should be visible by default whenever they are present override this."""
        return True

    def can_suppress(self) -> bool:
        """Return True if this runner is installed outside of Lutris, and not managed by it;
        only such a runner can be suppressed. A runner Lutris installed itself never is,
        whatever its configuration says."""
        if self.can_uninstall():
            return False
        return self.check_installed() or bool(self.flatpak_id and flatpak.is_app_installed(self.flatpak_id))

    def is_suppressed(self) -> bool:
        """Return True if this runner should be treated as uninstalled even though
        it is installed outside of Lutris. Externally-installed runners are suppressed
        by default; the user can unsuppress them to make them visible."""
        if not self.can_suppress():
            return False
        setting = self.runner_config.get("suppressed")
        if setting is not None:
            return bool(setting)
        return self.suppressed_by_default

    def suppress(self) -> None:
        """Mark this externally-installed runner as suppressed so Lutris treats it as not installed."""
        config = LutrisConfig(runner_slug=self.name)
        config.raw_runner_config["suppressed"] = True
        config.save()
        if not self.has_explicit_config:
            self._config = None  # force re-read from disk on next access

    def unsuppress(self) -> None:
        """Remove the suppressed mark so Lutris treats this runner as installed again."""
        config = LutrisConfig(runner_slug=self.name)
        config.raw_runner_config["suppressed"] = False
        config.save()
        if not self.has_explicit_config:
            self._config = None  # force re-read from disk on next access

    def can_install(self) -> bool:
        """Return False for runners Lutris never installs itself; their install()
        raises NonInstallableRunnerError."""
        return True

    def can_uninstall(self) -> bool:
        return os.path.isdir(self.directory)

    def uninstall(self, uninstall_callback: Callable[[], None] | None = None) -> None:
        runner_path = self.directory
        if os.path.isdir(runner_path):
            self.migrate_legacy_user_files()
            for build_dir in self.get_build_dirs():
                self.log_files_changed_since_install(build_dir)
            system.remove_folder(runner_path, completion_function=uninstall_callback)
        elif uninstall_callback:
            uninstall_callback()

    def force_stop_game(self, game_pids: Iterable[int]) -> None:
        """Stop the running game. If this leaves any game processes running,
        the caller will SIGKILL them (after a delay)."""
        kill_processes(signal.SIGTERM, game_pids)

    def keep_game_alive(self, game_pids: Iterable[int], game_thread_running: bool) -> bool:
        """Whether beat() should keep monitoring even though Lutris's own launch
        process (game_thread) may have exited.

        Most runners keep the game under game_thread, so this returns False and
        beat() uses its normal logic. Runners that launch the game out-of-process
        (e.g. Steam, which hands off to a Steam-managed process tree via a
        non-blocking URI) override this to (a) bridge the brief window between
        the launcher exiting and the game's process tree appearing, and (b) keep
        monitoring for the whole game lifetime.
        """
        return False

    def extract_icon(self, game_slug: str) -> bool | None:
        """The config UI calls this to extract the game icon. Most runners do not
        support this and do nothing. This is not called if a custom icon is installed
        for the game."""
        return None
