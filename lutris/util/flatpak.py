import configparser
import os
import shutil
from gettext import gettext as _

from lutris.exceptions import UnavailableRunnerError
from lutris.util import cache_single
from lutris.util.log import logger
from lutris.util.system import read_process_output

# The service that "flatpak-spawn --host" needs access to
HOST_COMMAND_BUS_NAME = "org.freedesktop.Flatpak"


def is_sandboxed() -> bool:
    return os.path.exists("/.flatpak-info") or bool(os.environ.get("FLATPAK_ID"))


def _flatpak_storage_roots() -> tuple[str, ...]:
    home = os.path.expanduser("~")
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return (os.path.join(data_home, "flatpak"), os.path.join(home, ".var", "app"), "/var/lib/flatpak")


def is_flatpak_owned_path(path: str) -> bool:
    """Return whether Flatpak manages this deployment or per-app data path."""
    if not path:
        return False
    resolved = os.path.realpath(os.path.expanduser(path))
    for root in _flatpak_storage_roots():
        root = os.path.realpath(root)
        if os.path.commonpath((resolved, root)) == root:
            return True
    return False


def is_game_data_directory(path: str, system_config: dict[str, str]) -> bool:
    """Allow trashing external game data, never Flatpak deployments or app data."""
    from lutris.util.system import is_removeable

    if not path or is_flatpak_owned_path(path):
        return False
    directory = os.path.abspath(os.path.expanduser(path))
    resolved = os.path.realpath(directory)
    # Protect parent directories too: trashing /var/lib or ~/.local/share
    # would also remove Flatpak-managed data below them.
    for root in _flatpak_storage_roots():
        root = os.path.realpath(root)
        if os.path.commonpath((resolved, root)) == resolved:
            return False
    return is_removeable(directory, system_config) and is_removeable(resolved, system_config)


@cache_single
def get_executable() -> str | None:
    """Return the executable used to access Flatpak. None if Flatpak is not installed.

    In the case where Lutris is a Flatpak, we use flatpak-spawn.
    """
    return shutil.which("flatpak-spawn") if is_sandboxed() else shutil.which("flatpak")


def is_installed() -> bool:
    """Returns Flatpak is installed"""
    return bool(get_executable())


def get_command() -> list[str]:
    """Return the full command used to interact with Flatpak."""
    exe = get_executable()
    if not exe:
        raise UnavailableRunnerError(_("Flatpak is not installed"))
    if "flatpak-spawn" in exe:
        return [exe, "--host", "flatpak"]
    return [exe]


@cache_single
def get_installed_apps() -> list[dict[str, str]]:
    if not is_installed():
        return []

    command = get_command() + ["list", "--columns=name,application,version,branch,arch,origin,installation"]
    package_list = read_process_output(command)
    packages = []
    for package in package_list.split("\n"):
        if package:
            try:
                name, appid, version, branch, arch, origin, installation = package.split("\t")
            except ValueError:
                logger.error("Not able to parse Flatpak output: %s", package)
                continue
            packages.append(
                {
                    "name": name,
                    "appid": appid,
                    "version": version,
                    "branch": branch,
                    "arch": arch,
                    "origin": origin,
                    "installation": installation,
                }
            )
    return packages


def is_app_installed(appid: str | None) -> bool:
    """Return whether an app is installed"""
    if not appid:
        return False
    for app in get_installed_apps():
        if app["appid"] == appid:
            return True
    return False


def can_run_host_commands(appid: str) -> bool | None:
    """Return whether an app may start programs outside its sandbox with 'flatpak-spawn --host'.
    None if we can't tell, for instance because the app is not installed."""
    if not is_installed():
        return None
    # This includes the permissions the user has changed. Not cached, as that can happen at any time.
    output = read_process_output(get_command() + ["info", "--show-permissions", appid])
    if not output:
        return None
    permissions = configparser.ConfigParser(delimiters=("=",), interpolation=None, strict=False)
    permissions.optionxform = str  # bus names are case-sensitive
    try:
        permissions.read_string(output)
    except configparser.Error as ex:
        logger.error("Not able to parse the permissions of %s: %s", appid, ex)
        return None
    if "session-bus" in permissions.get("Context", "sockets", fallback="").split(";"):
        return True  # The app can use the entire bus, so there is no policy for single names
    for name in (HOST_COMMAND_BUS_NAME, "org.freedesktop.*", "org.*"):
        policy = permissions.get("Session Bus Policy", name, fallback=None)
        if policy:  # The most specific name decides
            return policy in ("talk", "own")
    return False


def get_run_command(
    appid: str, arch: str | None = None, fcommand: str | None = None, branch: str | None = None
) -> list[str]:
    """Return command to launch a Flatpak app"""
    command = get_bare_run_command(arch, fcommand, branch)
    command.append(appid)
    return command


def get_bare_run_command(
    arch: str | None = None, fcommand: str | None = None, branch: str | None = None, installation: str | None = None
) -> list[str]:
    """Return command to launch a Flatpak app, without the app-id at the end;
    this is the 'command' of the flatpak runner itself, and a program's
    appid must be appended to it."""
    command = get_command()
    command.append("run")
    if installation in ("user", "system"):
        command.append(f"--{installation}")
    if arch:
        command.append(f"--arch={arch}")
    if fcommand:
        command.append(f"--command={fcommand}")
    if branch:
        command.append(f"--branch={branch}")
    return command
