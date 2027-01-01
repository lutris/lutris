"""Runner loaders"""

__all__ = [
    "atari800",
    "azahar",
    "cemu",
    "dolphin",
    "dosbox",
    "duckstation",
    "easyrpg",
    "flatpak",
    "fsuae",
    "hatari",
    "jzintv",
    "libretro",
    "linux",
    "mame",
    "mednafen",
    "mupen64plus",
    "o2em",
    "osmose",
    "pcsx2",
    "pico8",
    "reicast",
    "rpcs3",
    "ryujinx",
    "scummvm",
    "shadps4",
    "snes9x",
    "steam",
    "supermodel",
    "vice",
    "vita3k",
    "web",
    "wine",
    "xemu",
    "xenia",
    "yuzu",
    "zdoom",
]

# Make a copy of the builtin runners
# so that they can tracked separately from ADDON_RUNNERS
BUILTIN_RUNNERS = __all__[:]

from collections.abc import Callable
from types import ModuleType
from typing import TYPE_CHECKING, Any, cast

from lutris.exceptions import LutrisError, MisconfigurationError
from lutris.runners.commands import REGISTERED_TASK
from lutris.util.log import logger

if TYPE_CHECKING:
    from lutris.runners.runner import Runner

ADDON_RUNNERS: dict[str, type["Runner"]] = {}
_cached_runner_human_names: dict[str, str] = {}


class InvalidRunnerError(MisconfigurationError):
    """Raise if a runner name is used that is not known to Lutris."""


class RunnerInstallationError(LutrisError):
    """Raised if the attempt to install a runner fails, perhaps because
    of invalid data from a server."""


class NonInstallableRunnerError(LutrisError):
    """Raised if installed a runner that Lutris cannot install, like Flatpak.
    These must be installed separately."""


def get_runner_module(runner_name: str) -> ModuleType:
    if not is_valid_runner_name(runner_name):
        raise InvalidRunnerError("Invalid runner name '%s'" % runner_name)
    module = __import__("lutris.runners.%s" % runner_name, globals(), locals(), [runner_name], 0)
    if not module:
        raise InvalidRunnerError("Runner module for '%s' could not be imported." % runner_name)
    return module


def get_runner_command_module(runner_name: str) -> ModuleType:
    if not is_valid_runner_name(runner_name):
        raise InvalidRunnerError("Invalid runner name '%s'" % runner_name)
    module = __import__("lutris.runners.commands.%s" % runner_name, globals(), locals(), [runner_name], 0)
    if not module:
        raise InvalidRunnerError("No runner commands exist for '%s'." % runner_name)
    return module


def import_runner(runner_name: str) -> type["Runner"]:
    """Dynamically import a runner class."""
    if runner_name in ADDON_RUNNERS:
        return ADDON_RUNNERS[runner_name]

    runner_module = get_runner_module(runner_name)
    return cast(type["Runner"], getattr(runner_module, runner_name))


def import_task(runner: str, task: str) -> Callable[..., Any] | None:
    """Return a runner command task, and verifies that it is defined exactly by
    the command module, not something it imports."""
    try:
        runner_module = get_runner_command_module(runner)
    except InvalidRunnerError:
        return None
    return REGISTERED_TASK.get(f"{runner_module.__name__}.{task}")


def get_installed(sort: bool = True) -> list["Runner"]:
    """Return a list of installed runners (class instances). A runner that fails
    to load is logged and left out, so one broken runner can't break the whole list."""
    installed = []
    for runner_name in __all__:
        try:
            runner = import_runner(runner_name)()
            if runner.is_installed():
                installed.append(runner)
        except Exception as ex:
            logger.exception("Runner '%s' could not be loaded: %s", runner_name, ex)
    return sorted(installed) if sort else installed


def inject_runners(runners: dict[str, type["Runner"]]) -> None:
    """Registers the runners with the ADDON_RUNNERS dict
    if there are no registered runners matching the key
    """
    for runner_name in runners:
        if runner_name not in __all__:
            ADDON_RUNNERS[runner_name] = runners[runner_name]
            __all__.append(runner_name)
    _cached_runner_human_names.clear()


def remove_addon_runners(runner_names: list[str]) -> list[type["Runner"]]:
    """Unregister each runner from the ADDON_RUNNERS dict
    and return a list of the removed runner types
    """
    removed_runners: list[type["Runner"]] = []
    for runner_name in runner_names:
        if runner_name in ADDON_RUNNERS:
            if runner_type := ADDON_RUNNERS.pop(runner_name, None):
                removed_runners.append(runner_type)
            try:
                __all__.remove(runner_name)
            except ValueError:
                pass
        _cached_runner_human_names.pop(runner_name, None)
    return removed_runners


def get_runner_names() -> list[str]:
    return __all__


def is_valid_runner_name(runner_name: str) -> bool:
    return runner_name in __all__


def get_runner_human_name(runner_name: str) -> str:
    """Returns a human-readable name for a runner; as a convenience, if the name
    is falsy (None or blank) this returns an empty string. Provides caching for the
    names."""
    if runner_name:
        if runner_name not in _cached_runner_human_names:
            try:
                _cached_runner_human_names[runner_name] = import_runner(runner_name)().human_name
            except InvalidRunnerError:
                _cached_runner_human_names[runner_name] = runner_name  # an obsolete runner
        return _cached_runner_human_names[runner_name]

    return ""
