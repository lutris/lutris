"""Runs commands in the Steam Linux Runtime containers, which umu downloads and
keeps up to date."""

from enum import Enum

from lutris.util.log import logger


class Runtime(Enum):
    """The environments a game or a runner can be made to run in"""

    AUTO = "auto"
    HOST = "host"
    SCOUT = "scout"
    STEAMRT3 = "steamrt3"
    STEAMRT4 = "steamrt4"

    @property
    def is_container(self) -> bool:
        return self in _UMU_ENV


# Environment variables that tell umu which runtime to run a native command in
_UMU_ENV = {
    Runtime.SCOUT: {"PROTONPATH": "umu-scout"},
    Runtime.STEAMRT3: {"UMU_NO_PROTON": "1", "RUNTIMEPATH": "steamrt3"},
    Runtime.STEAMRT4: {"UMU_NO_PROTON": "1", "RUNTIMEPATH": "steamrt4"},
}

# The containers replace LD_LIBRARY_PATH with their own, so additional library
# paths have to be set once inside.
_LIBRARY_PATH_SCRIPT = 'export LD_LIBRARY_PATH="$1${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; shift; exec "$@"'
_SHELL = "sh"


def parse_runtime(name: str | None, default: Runtime = Runtime.AUTO) -> Runtime:
    """Return the runtime of that name, or the default if the name isn't one we know."""
    if not name:
        return default
    try:
        return Runtime(name)
    except ValueError:
        logger.warning("Unknown runtime '%s'", name)
        return default


def is_runtime_available() -> bool:
    """True if Lutris has the means to run commands in a runtime container"""
    from lutris.exceptions import MissingExecutableError
    from lutris.util.wine import proton

    try:
        proton.get_umu_path()
        return True
    except MissingExecutableError:
        return False


def get_runtime_env(runtime: Runtime) -> dict[str, str]:
    """Return the environment variables needed to run a command in a runtime container"""
    from lutris.util.wine import proton

    if not runtime.is_container:
        return {}
    return {"GAMEID": proton.DEFAULT_GAMEID, **_UMU_ENV[runtime]}


def get_runtime_command(runtime: Runtime, command: list[str], library_paths: list[str] | None = None) -> list[str]:
    """Return the command that runs the given one in a runtime container; this needs
    the environment from get_runtime_env(). The library paths are searched before
    the libraries of the runtime."""
    from lutris.util.wine import proton

    if not runtime.is_container:
        return command
    runtime_command = [proton.get_umu_path()]
    if library_paths:
        runtime_command += [_SHELL, "-c", _LIBRARY_PATH_SCRIPT, _SHELL, ":".join(library_paths)]
    return runtime_command + command
