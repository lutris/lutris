"""Runs commands in the Steam Linux Runtime containers, which umu downloads and
keeps up to date."""

import glob
import os
import subprocess
from enum import Enum

from lutris.util import cache_single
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


def get_umu_data_path() -> str:
    """Return the folder umu downloads the runtimes to"""
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data_home, "umu")


def can_start_runtime_container() -> bool:
    """False if the runtime containers are known not to start on this system, as when
    AppArmor or a sysctl forbids the user namespaces bubblewrap needs. This runs the
    check Steam itself uses, which comes with the runtimes; until umu has downloaded
    one, we can't tell, and assume the containers work."""
    try:
        return _check_runtime_requirements()
    except FileNotFoundError:
        return True


@cache_single
def _check_runtime_requirements() -> bool:
    # Raising when there's no checker yet keeps that out of the cache
    pattern = os.path.join(get_umu_data_path(), "*", "pressure-vessel", "bin", "steam-runtime-check-requirements")
    checker_paths = sorted(glob.glob(pattern))
    if not checker_paths:
        raise FileNotFoundError(pattern)
    try:
        result = subprocess.run([checker_paths[-1]], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        logger.exception("Unable to check whether the runtime containers can start")
        return True
    if result.returncode != 0:
        logger.warning(
            "The runtime containers can't start on this system; using the host instead by default:\n%s",
            (result.stderr or result.stdout).strip(),
        )
        return False
    return True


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
