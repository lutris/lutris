"""Utilities for manipulating Wine"""

import os
import signal
import subprocess
import time
from collections import OrderedDict
from gettext import gettext as _
from typing import Any

from lutris.api import normalize_version_architecture
from lutris.exceptions import MisconfigurationError, MissingExecutableError, UnspecifiedVersionError
from lutris.settings import WINE_DIR
from lutris.util import cache_single, linux, system
from lutris.util.log import logger
from lutris.util.process import Process
from lutris.util.strings import get_natural_sort_key, parse_version
from lutris.util.wine import fsync, proton

WINE_DEFAULT_ARCH: str = "win64" if linux.LINUX_SYSTEM.is_64_bit else "win32"
GE_PROTON_LATEST: str = "ge-proton"
WINE_PATHS: dict[str, str] = {
    "winehq-devel": "/opt/wine-devel/bin/wine",
    "winehq-staging": "/opt/wine-staging/bin/wine",
    "wine-development": "/usr/lib/wine-development/wine",
    "system": "wine",
}

# Insert additional system-wide Wine installations.
try:
    if system.path_exists("/usr/lib"):
        for _candidate in os.listdir("/usr/lib/"):
            if _candidate.startswith("wine-"):
                _wine_path = os.path.join("/usr/lib/", _candidate, "bin/wine")
                if os.path.isfile(_wine_path):
                    WINE_PATHS["System " + _candidate] = _wine_path
    _candidate = None
    _wine_path = None
except Exception as ex:
    logger.exception("Unable to enumerate system Wine versions: %s", ex)


def detect_arch(prefix_path: str | None = None, wine_path: str | None = None) -> str:
    """Given a Wine prefix path, return its architecture.

    Existing prefixes are detected from their registry. For a prefix that does not
    exist yet we fall back to the host default (64-bit on a 64-bit system): 32-bit
    prefixes should only be created on a 32-bit host or when the user explicitly
    asks for one. Older Wine builds shipped a separate 'wine64' binary, but modern
    builds using the new WoW64 mode ship a single 'wine' binary, so the absence of
    'wine64' no longer implies a 32-bit-only build."""
    # An existing prefix's registry is authoritative, even with 64-bit Wine.
    if prefix_path and is_prefix_directory(prefix_path):
        return detect_prefix_arch(prefix_path)
    if wine_path:
        if proton.is_proton_path(wine_path) or system.path_exists(wine_path + "64"):
            return "win64"
    return WINE_DEFAULT_ARCH


def is_prefix_directory(prefix_path: str) -> bool:
    """Detects if a path is ther oot of a Wine prefix; to be one, it must contain
    a 'system.reg' file."""
    if not prefix_path:
        return False

    prefix_path = os.path.expanduser(prefix_path)
    registry_path = os.path.join(prefix_path, "system.reg")
    return os.path.isdir(prefix_path) and os.path.isfile(registry_path)


def detect_prefix_arch(prefix_path: str) -> str:
    """Return the architecture of the prefix found in `prefix_path`"""
    if not is_prefix_directory(prefix_path):
        raise RuntimeError("Prefix not found: %s" % prefix_path)

    prefix_path = os.path.expanduser(prefix_path)
    registry_path = os.path.join(prefix_path, "system.reg")
    with open(registry_path, "r", encoding="utf-8") as registry:
        for _line_no in range(5):
            line = registry.readline()
            if "win64" in line:
                return "win64"
            if "win32" in line:
                return "win32"
    logger.error("Failed to detect Wine prefix architecture in %s; defaulting to %s.", prefix_path, WINE_DEFAULT_ARCH)
    return WINE_DEFAULT_ARCH


def set_drive_path(prefix: str, letter: str, path: str) -> None:
    """Changes the path to a Wine drive"""
    dosdevices_path = os.path.join(prefix, "dosdevices")
    if not system.path_exists(dosdevices_path):
        raise OSError("Invalid prefix path %s" % prefix)
    drive_path = os.path.join(dosdevices_path, letter + ":")
    if system.path_exists(drive_path):
        os.remove(drive_path)
    logger.debug("Linking %s to %s", drive_path, path)
    system.create_symlink(path, drive_path)


def is_gstreamer_build(wine_path: str) -> bool:
    """Returns whether a wine build ships with gstreamer libraries.
    This allows to set GST_PLUGIN_SYSTEM_PATH_1_0 for the builds that support it.
    """
    base_path = os.path.dirname(os.path.dirname(wine_path))
    return system.path_exists(os.path.join(base_path, "lib64/gstreamer-1.0"))


def is_winewayland_available(runner_version: str) -> bool:
    """Check if winewayland graphics driver available"""
    files_dir = get_runner_files_dir_for_version(runner_version)
    if files_dir:
        winewayland_paths = (
            "lib64/wine/x86_64-windows/winewayland.drv",
            "lib64/wine/i386-windows/winewayland.drv",
            "lib/wine/x86_64-windows/winewayland.drv",
            "lib/wine/i386-windows/winewayland.drv",
        )
        return any(os.path.exists(os.path.join(files_dir, winewayland_path)) for winewayland_path in winewayland_paths)

    # If there's no file dir to check, we assume Wayland is available- this
    # happens for GE_PROTON_LATEST.
    return True


def is_installed_systemwide() -> bool:
    """Return whether Wine is installed outside of Lutris"""
    for build in WINE_PATHS.values():
        if system.can_find_executable(build):
            return True
    return False


def list_system_wine_versions() -> list[str]:
    """Return the list of wine versions installed on the system"""
    versions = [name for name, path in WINE_PATHS.items() if get_system_wine_version(path)]
    return sorted(versions, key=get_natural_sort_key, reverse=True)


def list_lutris_wine_versions() -> list[str]:
    """Return the list of wine versions installed by lutris"""
    if not system.path_exists(WINE_DIR):
        return []
    versions = []
    for dirname in version_sort(os.listdir(WINE_DIR), reverse=True):
        try:
            wine_path = os.path.join(WINE_DIR, dirname, "bin/wine")
            if wine_path and os.path.isfile(wine_path):
                versions.append(dirname)
        except MisconfigurationError:
            pass  # if it's not properly installed, skip it
    return sorted(versions, key=get_natural_sort_key, reverse=True)


@cache_single
def get_installed_wine_versions() -> list[str]:
    """Return the list of Wine versions installed, with no duplicates and in
    the presentation order."""
    # A dict, unlike a set, removes duplicates while keeping the order
    versions = dict.fromkeys(
        [
            GE_PROTON_LATEST,
            *proton.list_proton_versions(),
            *list_lutris_wine_versions(),
            *list_system_wine_versions(),
        ]
    )
    return list(versions)


def clear_wine_version_cache() -> None:
    get_installed_wine_versions.cache_clear()
    proton.get_proton_versions.cache_clear()
    proton.get_umu_path.cache_clear()


def are_wine_versions_cached() -> bool:
    """True if the installed Wine and Proton versions can be obtained without
    searching for them on disk."""
    return get_installed_wine_versions.is_cached and proton.get_proton_versions.is_cached


def refresh_wine_version_cache() -> bool:
    """Search for the installed Wine and Proton versions again, and return True if
    they are not what we had cached.

    This looks into every Steam library, which can take seconds if one is on a drive
    that has to spin up, so it should be called on a worker thread. Other threads keep
    getting the previously cached versions until the search is over."""
    previous_versions = get_installed_wine_versions() if are_wine_versions_cached() else None
    start_time = time.monotonic()

    try:
        proton.get_umu_path.refresh()
    except MissingExecutableError:
        pass  # No umu means no Proton, which get_proton_versions() copes with

    proton.get_proton_versions.refresh()
    versions = get_installed_wine_versions.refresh()

    changed = versions != previous_versions
    logger.debug(
        "Found %d Wine versions in %.2fs (%s)",
        len(versions),
        time.monotonic() - start_time,
        "changed" if changed else "unchanged",
    )
    return changed


def get_runner_files_dir_for_version(version: str) -> str | None:
    """This returns the path to the root of the Wine files for a specific version. The
    'bin' directory for that version is there, and we can place more directories there.
    If we shouldn't do that, this will return None."""
    if version == GE_PROTON_LATEST:
        return None
    if version in WINE_PATHS:
        return None
    elif proton.is_proton_version(version):
        return proton.get_proton_wine_files_dir(version)
    else:
        return find_wine_runner_dir_for_version(version) or os.path.join(WINE_DIR, version)


def find_wine_runner_dir_for_version(version: str) -> str | None:
    """Return the directory in WINE_DIR that holds a Wine version, or None if there is none.

    The Wine builds Lutris downloads are installed into folders whose names end with an
    architecture, but a version may be given without one, as the Lutris API names them;
    so this tries the version as given first, then with the system's architecture added."""
    if not version or version in (".", "..") or os.path.basename(version) != version:
        return None  # not a folder name; never let this escape WINE_DIR

    for name in dict.fromkeys([version, normalize_version_architecture(version)]):
        path = os.path.join(WINE_DIR, name)
        if os.path.isdir(path):
            return path
    return None


def normalize_wine_version(version: str | None) -> str:
    """Add the system's architecture to a Wine version that names a build in WINE_DIR, if
    it has none. System Wine, 'custom' and Proton versions are left alone, since their names
    never carry an architecture."""
    if not version:
        return ""
    if version in (GE_PROTON_LATEST, "custom") or version in WINE_PATHS or proton.is_proton_version(version):
        return version
    return normalize_version_architecture(version)


def get_wine_path_for_version(version: str, config: dict | None = None) -> str:
    """Return the absolute path of a wine executable for a given version,
    or the configured version if you don't ask for a version."""
    if not version and config:
        version = config["version"]

    if not version:
        raise UnspecifiedVersionError(_("The Wine version must be specified."))

    if version == GE_PROTON_LATEST:
        return proton.get_umu_path()
    if version in WINE_PATHS:
        return system.find_required_executable(WINE_PATHS[version])
    if proton.is_proton_version(version):
        return proton.get_proton_wine_path(version)
    if version == "custom":
        if config is None:
            raise RuntimeError("Custom wine paths are only supported when a configuration is available.")
        wine_path = config.get("custom_wine_path")
        if not wine_path:
            raise RuntimeError("The 'custom' Wine version can be used only if the custom wine path is set.")
        return wine_path
    wine_dir = find_wine_runner_dir_for_version(version) or os.path.join(WINE_DIR, version)
    return os.path.join(wine_dir, "bin/wine")


def parse_wine_version(version: str) -> tuple[list[int], str, str]:
    """This is a specialized parse_version() that adjusts some odd
    Wine versions for correct parsing."""
    version = version.replace("Proton7-", "Proton-7.")
    version = version.replace("Proton8-", "Proton-8.")
    version = version.replace("Proton9-", "Proton-9.")
    return parse_version(version)


def version_sort(versions: list[str], reverse: bool = False) -> list[str]:
    def version_key(version: str) -> list[Any]:
        version_list, suffix, prefix = parse_wine_version(version)
        # Normalize the length of sub-versions
        sort_key: list[Any] = list(version_list) + [0] * (10 - len(version_list))
        sort_key.append(suffix)
        sort_key.append(prefix)
        return sort_key

    return sorted(versions, key=version_key, reverse=reverse)


def is_esync_limit_set() -> bool:
    """Checks if the number of files open is acceptable for esync usage."""
    return linux.LINUX_SYSTEM.has_enough_file_descriptors()


def is_fsync_supported() -> bool:
    """Checks if the running kernel has Valve's futex patch applied."""
    try:
        return fsync.get_fsync_support()
    except subprocess.TimeoutExpired as ex:
        # This is not cached, so we check again the next time
        logger.warning("Unable to check for fsync support: %s", ex)
        return False


def get_default_wine_version() -> str:
    """Return the default version of wine."""
    return GE_PROTON_LATEST


def get_system_wine_version(wine_path: str = "wine") -> str:
    """Return the version of Wine installed on the system."""
    if wine_path != "wine" and not system.path_exists(wine_path):
        return ""
    if wine_path == "wine" and not system.can_find_executable("wine"):
        return ""
    version = system.read_process_output([wine_path, "--version"])
    if not version:
        logger.error("Error reading wine version for %s", wine_path)
        return ""
    if version.startswith("wine-"):
        version = version[5:]
    return version


def get_real_executable(windows_executable: str, working_dir: str | None) -> tuple[str, list[str], str | None]:
    """Given a Windows executable, return the real program
    capable of launching it along with necessary arguments."""

    exec_name = windows_executable.lower()

    if exec_name.endswith(".msi"):
        return ("msiexec", ["/i", windows_executable], working_dir)

    if exec_name.endswith(".bat"):
        if not working_dir or os.path.dirname(windows_executable) == working_dir:
            working_dir = os.path.dirname(windows_executable)
            windows_executable = os.path.basename(windows_executable)
        return ("cmd", ["/C", windows_executable], working_dir)

    if exec_name.endswith(".lnk"):
        return ("start", ["/unix", windows_executable], working_dir)

    return (windows_executable, [], working_dir)


def get_overrides_env(overrides: dict[str, str]) -> str:
    """
    Output a string of dll overrides usable with WINEDLLOVERRIDES
    See: https://wiki.winehq.org/Wine_User%27s_Guide#WINEDLLOVERRIDES.3DDLL_Overrides
    """
    default_overrides = {"winemenubuilder": ""}
    overrides.update(default_overrides)
    override_buckets: dict[str, list] = OrderedDict(
        [("n,b", []), ("b,n", []), ("b", []), ("n", []), ("d", []), ("", [])]
    )
    for dll, value in overrides.items():
        if not value:
            value = ""
        value = value.replace(" ", "")
        value = value.replace("builtin", "b")
        value = value.replace("native", "n")
        value = value.replace("disabled", "")
        try:
            override_buckets[value].append(dll)
        except KeyError:
            logger.error("Invalid override value %s", value)
            continue

    override_strings = []
    for value, dlls in override_buckets.items():
        if not dlls:
            continue
        override_strings.append("{}={}".format(",".join(sorted(dlls)), value))
    return ";".join(override_strings)


# Every process running under Wine, the Windows programs included, is running one of
# these; matching names or command lines instead also catches programs that just mention
# 'wine' or '.exe' (an editor with a file open, say).
WINE_BINARIES = {"wine", "wine64", "wine-preloader", "wine64-preloader", "wineserver", "wineserver64"}


def is_wine_process(pid: int) -> bool:
    """True if the process 'pid' is running one of Wine's own binaries."""
    try:
        executable = os.readlink("/proc/%s/exe" % pid)
    except OSError:
        return False  # it has exited, or isn't ours to inspect
    # Linux marks a binary replaced on disk while it runs, as a Proton update might do
    executable = executable.removesuffix(" (deleted)")
    return os.path.basename(executable) in WINE_BINARIES


def kill_all_wine_processes() -> int:
    """Kill all Wine-related processes on the system.

    Returns the number of processes killed."""
    killed = 0
    for pid in system.get_running_pid_list():
        if not is_wine_process(pid):
            continue
        try:
            logger.info("Killing Wine process %s (%s)", pid, Process(pid).name)
            os.kill(pid, signal.SIGKILL)
            killed += 1
        except (ProcessLookupError, PermissionError):
            continue
    logger.info("Killed %d Wine processes", killed)
    return killed
