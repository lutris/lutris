"""System utilities"""

import hashlib
import os
import re
import shutil
import stat
import string
import subprocess
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from gettext import gettext as _
from pathlib import Path
from typing import IO

from gi.repository import Gio, GLib

from lutris import settings
from lutris.exceptions import MissingExecutableError
from lutris.util.log import logger
from lutris.util.portals import TrashPortal

# Home folders that should never get deleted.
PROTECTED_HOME_FOLDERS = (
    _("Documents"),
    _("Downloads"),
    _("Desktop"),
    _("Pictures"),
    _("Videos"),
    _("Projects"),
    _("Games"),
)


def get_environment() -> dict[str, str]:
    """Return a safe to use copy of the system's environment.
    Values starting with BASH_FUNC can cause issues when written in a text file."""
    return {key: value for key, value in os.environ.items() if not key.startswith("BASH_FUNC")}


def execute(
    command: list[str],
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    quiet: bool = False,
    shell: bool = False,
    timeout: float | None = None,
) -> str:
    """
    Execute a system command and return its standard output; standard error is discarded.

    Params:
        command (list): A list containing an executable and its parameters
        env (dict): Dict of values to add to the current environment
        cwd (str): Working directory
        quiet (bool): Do not display log messages
        timeout (int): Number of seconds the program is allowed to run, disabled by default.
            After that it is killed, and the output is empty as for any other failure. Set this
            for programs that only answer a question, since one that hangs would freeze Lutris.

    Returns:
        str: stdout output
    """
    stdout, _stderr = _execute(command, env=env, cwd=cwd, quiet=quiet, shell=shell, timeout=timeout)
    return stdout


def execute_with_error(
    command: list[str],
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    quiet: bool = False,
    shell: bool = False,
    timeout: float | None = None,
    stderr_file: IO[bytes] | None = None,
) -> tuple[str, str]:
    """
    Execute a system command and return its standard output and; standard error in a tuple.

    Params:
        command (list): A list containing an executable and its parameters
        env (dict): Dict of values to add to the current environment
        cwd (str): Working directory
        quiet (bool): Do not display log messages
        timeout (int): Number of seconds the program is allowed to run, disabled by default.
            After that it is killed, and the output is empty as for any other failure. Set this
            for programs that only answer a question, since one that hangs would freeze Lutris.
        stderr_file (IO): Binary file to collect stderr in, instead of a pipe; its content is
            still returned. Only required for commands that leave a process behind holding the
            stderr they inherited, since a pipe would not reach EOF until that process exits.

    Returns:
        str, str: stdout output and stderr output
    """
    return _execute(
        command,
        env=env,
        cwd=cwd,
        capture_stderr=stderr_file if stderr_file is not None else True,
        quiet=quiet,
        shell=shell,
        timeout=timeout,
    )


def _execute(
    command: list[str],
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    capture_stderr: bool | IO[bytes] = False,
    quiet: bool = False,
    shell: bool = False,
    timeout: float | None = None,
) -> tuple[str, str]:
    # Check if the executable exists
    if not command:
        logger.error("No executable provided!")
        return "", ""
    if os.path.isabs(command[0]) and not path_exists(command[0]):
        logger.error("No executable found in %s", command)
        return "", ""

    if not quiet:
        logger.debug("Executing %s", " ".join([str(i) for i in command]))

    # Set up environment
    existing_env = get_environment()
    if env:
        if not quiet:
            logger.debug(" ".join("{}={}".format(k, v) for k, v in env.items()))
        env = {k: v for k, v in env.items() if v is not None}
        existing_env.update(env)

    # A caller can hand us a file to collect stderr in; we read it back below. Otherwise
    # we pipe it, which is cheaper but not always safe - see execute_with_error().
    stderr_file = None if isinstance(capture_stderr, bool) else capture_stderr
    if stderr_file is not None:
        stderr_dest: IO[bytes] | int = stderr_file
    else:
        stderr_dest = subprocess.PIPE if capture_stderr else subprocess.DEVNULL

    try:
        with subprocess.Popen(
            command,
            shell=shell,
            stdout=subprocess.PIPE,
            stderr=stderr_dest,
            env=existing_env,
            cwd=cwd,
            errors="replace",
        ) as command_process:
            try:
                stdout, stderr = command_process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # Popen does not stop the process by itself, and leaving the 'with' block waits
                # for it to exit, however long that takes. So without this, the timeout is useless.
                command_process.kill()
                raise
    except (OSError, TypeError) as ex:
        logger.error("Could not run command %s (env: %s): %s", command, env, ex)
        return "", ""
    except subprocess.TimeoutExpired:
        logger.error("Command %s timed out after %s seconds", command, timeout)
        return "", ""

    if stderr_file is not None:
        stderr_file.seek(0)
        stderr = stderr_file.read().decode("utf-8", errors="replace")

    return stdout.strip(), (stderr or "").strip()


def spawn(
    command: Sequence[str],
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    quiet: bool = False,
    shell: bool = False,
) -> None:
    """
    Execute a system command but discard its results and do not wait
    for it to complete.

    Params:
        command (list): A list containing an executable and its parameters
        env (dict): Dict of values to add to the current environment
        cwd (str): Working directory
        quiet (bool): Do not display log messages
    """

    # Check if the executable exists
    if not command:
        logger.error("No executable provided!")
        return
    if os.path.isabs(command[0]) and not path_exists(command[0]):
        logger.error("No executable found in %s", command)
        return

    if not quiet:
        logger.debug("Spawning %s", " ".join([str(i) for i in command]))

    # Set up environment
    existing_env = get_environment()
    if env:
        if not quiet:
            logger.debug(" ".join("{}={}".format(k, v) for k, v in env.items()))
        env = {k: v for k, v in env.items() if v is not None}
        existing_env.update(env)

    # Piping stderr can cause slowness in the programs, use carefully
    # (especially when using regedit with wine)
    try:
        subprocess.Popen(  # pylint: disable=consider-using-with
            command, shell=shell, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=existing_env, cwd=cwd
        )
    except (OSError, TypeError) as ex:
        logger.error("Could not run command %s (env: %s): %s", command, env, ex)


def read_process_output(
    command: Sequence[str],
    timeout: int = 5,
    env: Mapping[str, str] | None = None,
    error_result: str | None = "",
    stderr_handler: Callable[[str], None] | None = None,
) -> str:
    """Return the output of a command as a string; if 'error_result' is not None,
    returns that on errors. If it is, raises an exception instead.

    When 'stderr_handler' is given, the command's stderr is captured and passed
    to it as a string instead of being inherited by this process; use this to
    inspect (and selectively log) noisy output from tools like vulkaninfo."""
    try:
        if stderr_handler is not None:
            completed = subprocess.run(
                command,
                timeout=timeout,
                env=env,
                encoding="utf-8",
                errors="ignore",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            stderr_handler(completed.stderr)
            return completed.stdout.strip()
        return subprocess.check_output(command, timeout=timeout, env=env, encoding="utf-8", errors="ignore").strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as ex:
        logger.error("%s command failed: %s", command, ex)
        if error_result is None:
            raise
        return error_result


def get_md5_in_zip(filename: str) -> str | None:
    """Return the md5 hash of a file in a zip"""
    with zipfile.ZipFile(filename, "r") as archive:
        files = [info.filename for info in archive.infolist() if not info.is_dir()]
        if not files:
            logger.warning("No file found in archive %s", filename)
            return None
        if len(files) > 1:
            logger.warning("More than 1 file in archive %s, reading 1st one: %s", filename, files[0])
        with archive.open(files[0]) as file_in_zip:
            _hash = read_file_md5(file_in_zip)
    return _hash


def get_md5_hash(filename: str) -> bool | str:
    """Return the md5 hash of a file."""
    try:
        with open(filename, "rb") as _file:
            _hash = read_file_md5(_file)
    except IOError:
        logger.warning("Error reading %s", filename)
        return False
    return _hash


def read_file_md5(filedesc: IO[bytes]) -> str:
    md5 = hashlib.md5()
    for chunk in iter(lambda: filedesc.read(8192), b""):
        md5.update(chunk)
    return md5.hexdigest()


def get_file_checksum(filename: str, hash_type: str) -> str:
    """Return the checksum of type `hash_type` for a given filename"""
    hasher = hashlib.new(hash_type)
    with open(filename, "rb") as input_file:
        for chunk in iter(lambda: input_file.read(4096), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def is_executable(exec_path: str) -> bool:
    """Return whether exec_path is an executable"""
    return os.access(exec_path, os.X_OK)


def make_executable(exec_path: str) -> None:
    file_stats = os.stat(exec_path)
    os.chmod(exec_path, file_stats.st_mode | stat.S_IEXEC)


def can_find_executable(exec_name: str) -> bool:
    """Checks if an executable can be located; if false,
    find_executable will return None, and find_required_executable
    will raise an exception."""
    return bool(find_executable(exec_name))


def find_executable(exec_name: str) -> str | None:
    """Return the absolute path of an executable, or None if
    it could not be found."""
    if not exec_name:
        return None
    path = shutil.which(exec_name)
    if path and os.path.exists(path):
        return path
    # In Flatpak, shutil.which may return paths under /usr/bin that
    # don't actually exist; the real binary is in /app/bin.
    app_path = os.path.join("/app/bin", exec_name)
    if os.path.exists(app_path):
        return app_path
    return path


def find_required_executable(exec_name: str) -> str:
    """Return the absolute path of an executable, but raises a
    MissingExecutableError if it could not be found."""
    exe = find_executable(exec_name)
    if not exe:
        raise MissingExecutableError(_("The executable '%s' could not be found.") % exec_name)
    return exe


def get_pid(program: str, multiple: bool = False) -> str | list[str] | None:
    """Return pid of process.

    :param str program: Name of the process.
    :param bool multiple: If True and multiple instances of the program exist,
        return all of them; if False only return the first one.
    """
    # This has no timeout on purpose: None would mean that the program is not running, but
    # SteamRunner.force_stop_game() needs the PID of Steam so that it doesn't kill it.
    pids = execute(["pgrep", program])
    if not pids.strip():
        return None
    pids = pids.split()
    if multiple:
        return pids
    return pids[0]


def is_process_running(pattern: str, filter_string: str | None = None) -> bool:
    """Check if a process matching a pattern is running.

    Uses pgrep -f to match against the full command line.

    Args:
        pattern: String to match against the full command line.
            Regex metacharacters are escaped automatically.
        filter_string: If provided, only return True if this string
            also appears in the matching process's command line.
            Useful for filtering by wine prefix path.
    """
    pattern = re.escape(pattern)
    try:
        result = subprocess.run(["pgrep", "-a", "-f", pattern], capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        return False
    except subprocess.TimeoutExpired as ex:
        # Same answer as without pgrep: we can't tell, so don't claim that it is running
        logger.error("Unable to look for running processes: %s", ex)
        return False
    if result.returncode != 0:
        return False
    if not filter_string:
        return True
    return any(filter_string in line for line in result.stdout.splitlines())


def python_identifier(unsafe_string: str) -> str:
    """Converts a string to something that can be used as a python variable"""

    def _dashrepl(matchobj: re.Match[str]) -> str:
        return matchobj.group(0).replace("-", "_")

    return re.sub(r"(\${)([\w-]*)(})", _dashrepl, unsafe_string)


def substitute(string_template: str, variables: dict[str, str]) -> str:
    """Expand variables on a string template

    Args:
        string_template (str): template with variables preceded by $
        variables (dict): mapping of variable identifier > value

    Return:
        str: String with substituted values
    """
    string_template = python_identifier(str(string_template))
    identifiers = variables.keys()

    # We support dashes in identifiers but they are not valid in python
    # identifiers, which is a requirement for the templating engine we use
    # Replace the dashes with underscores in the mapping and template
    variables = dict((k.replace("-", "_"), v) for k, v in variables.items())
    for identifier in identifiers:
        string_template = string_template.replace("${}".format(identifier), "${}".format(identifier.replace("-", "_")))

    template = string.Template(string_template)
    if string_template in list(variables.keys()):
        return variables[string_template]
    return template.safe_substitute(variables)


def _match_regex(regex: re.Pattern[str] | None, path: str) -> bool:
    if not regex:
        return True
    match = regex.match(path)
    if match:
        logger.debug("Path %s matches regex, copying", path)
    return bool(match)


def merge_folders(source: str, destination: str, regex: re.Pattern[str] | None = None) -> None:
    """Merges the content of source to destination"""
    logger.debug("Merging %s into %s", source, destination)
    # We do not use shutil.copytree() here because that would copy
    # the file permissions, and we do not want them.
    source = os.path.abspath(source)
    for dirpath, dirnames, filenames in os.walk(source):
        source_relpath = dirpath[len(source) :].strip("/")
        dst_abspath = os.path.join(destination, source_relpath)
        for dirname in dirnames:
            if not _match_regex(regex, os.path.join(source_relpath, dirname)):
                continue
            new_dir = os.path.join(dst_abspath, dirname)
            source_dir = os.path.join(dirpath, dirname)
            if os.path.islink(source_dir):
                # os.walk() lists a link to a folder with the folders, but doesn't enter it;
                # copy the link itself, as shutil.copy() does below for links to files.
                if not os.path.lexists(new_dir):
                    os.makedirs(dst_abspath, exist_ok=True)
                    os.symlink(os.readlink(source_dir), new_dir)
                continue
            logger.debug("creating dir: %s", new_dir)
            try:
                os.mkdir(new_dir)
            except OSError:
                pass
        for filename in filenames:
            # logger.debug("Copying %s", filename)
            if not _match_regex(regex, os.path.join(source_relpath, filename)):
                continue
            if not os.path.exists(dst_abspath):
                os.makedirs(dst_abspath)
            shutil.copy(os.path.join(dirpath, filename), os.path.join(dst_abspath, filename), follow_symlinks=False)


def move_without_overwriting(source: str, destination: str) -> None:
    """Move a file or a folder to 'destination'. Folders are merged into an existing one;
    a file the destination already has is kept, and the one in 'source' stays where it is."""
    if os.path.isdir(source) and not os.path.islink(source) and os.path.isdir(destination):
        for name in os.listdir(source):
            move_without_overwriting(os.path.join(source, name), os.path.join(destination, name))
        if not os.listdir(source):
            os.rmdir(source)
        return
    if os.path.lexists(destination):
        logger.warning("Not moving %s: %s already exists", source, destination)
        return
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    shutil.move(source, destination)


def remove_folder(
    path: str,
    completion_function: TrashPortal.CompletionFunction | None = None,
    error_function: TrashPortal.ErrorFunction | None = None,
) -> None:
    """Trashes a folder specified by path. When a GLib main loop is running
    (GUI mode) this operates asynchronously via the Trash portal. When no
    main loop is running (CLI mode) this iterates the GLib main context
    until the trash operation completes, so the folder is gone on return.
    """
    if not os.path.exists(path):
        logger.warning("Non existent path: %s", path)
        if completion_function:
            completion_function()
        return
    if os.path.samefile(os.path.expanduser("~"), path):
        if error_function:
            error_function(RuntimeError("Lutris tried to trash home directory!"))
        return

    if GLib.main_depth() > 0:
        logger.debug("Trashing folder %s", path)
        TrashPortal([path], completion_function=completion_function, error_function=error_function)
    else:
        from lutris.util.jobs import run_until_complete

        logger.debug("Trashing folder %s (sync)", path)

        def _start_trash(
            completion_function: TrashPortal.CompletionFunction | None = None,
            error_function: TrashPortal.ErrorFunction | None = None,
        ) -> None:
            TrashPortal([path], completion_function=completion_function, error_function=error_function)

        try:
            run_until_complete(_start_trash)
        except Exception as ex:
            if error_function:
                error_function(ex)
            else:
                raise
        else:
            if completion_function:
                completion_function()


def delete_folder(path: str) -> bool:
    """Delete a folder specified by path immediately. The folder will not
    be recoverable, so consider remove_folder() instead.

    Returns true if the folder was successfully deleted.
    """
    if not os.path.exists(path):
        logger.warning("Non existent path: %s", path)
        return False
    if os.path.samefile(os.path.expanduser("~"), path):
        raise RuntimeError("Lutris tried to erase home directory!")
    logger.debug("Deleting folder %s", path)
    try:
        shutil.rmtree(path)
    except OSError as ex:
        logger.error("Failed to delete folder %s: %s (Error code %s)", path, ex.strerror, ex.errno)
        return False
    return True


def create_folder(path: str) -> str | None:
    """Creates a folder specified by path"""
    if not path:
        return None
    path = os.path.expanduser(path)
    os.makedirs(path, exist_ok=True)
    return path


def list_unique_folders(folders: Iterable[str]) -> Iterable[str]:
    """Deduplicate directories with the same Device.Inode"""
    unique_dirs = {}
    for folder in folders:
        folder_stat = os.stat(folder)
        identifier = "%s.%s" % (folder_stat.st_dev, folder_stat.st_ino)
        if identifier not in unique_dirs:
            unique_dirs[identifier] = folder
    return unique_dirs.values()


def is_removeable(path: str, system_config: dict[str, str]) -> bool:
    """Check if a folder is safe to remove (not system or home, ...). This needs the
    system config dict so it can check the default game path, too."""
    if not path_exists(path):
        return False

    parts = path.strip("/").split("/")

    if not parts:
        return False

    if parts[0] == "var":
        # Fedora Silverblue puts mount points under /var since they are mutable
        # so we'll special case /var/mnt/<drive>/* and /var/media/<drive>/*,
        # and /var/home/<user>/* (since /home is a symlink to /var/home).
        if len(parts) > 3 and parts[1] in ("mnt", "media"):
            return True
        if len(parts) > 1 and parts[1] == "home":
            parts = parts[1:]
        else:
            return False

    if parts[0] in ("usr", "lib", "etc", "boot", "sbin", "bin"):
        # Path is part of the system folders
        return False

    if parts[0] == "home":
        if len(parts) <= 2:
            return False
        if len(parts) == 3 and parts[2] in PROTECTED_HOME_FOLDERS:
            return False

    if system_config:
        default_game_path = system_config.get("game_path")
        if path_contains(path, default_game_path, resolve_symlinks=False):
            return False

    return True


def fix_path_case(path: str) -> str:
    """Do a case-insensitive check, return the real path with correct case. If the path is
    not for a real file, this corrects as many components as do exist."""
    if not path or os.path.exists(path) or not path.startswith("/"):
        # If a path isn't provided, or it exists as is, or is a relative path, just return it.
        return path
    parts = path.strip("/").split("/")
    current_path = "/"
    for part in parts:
        parent_path = current_path
        current_path = os.path.join(current_path, part)
        if not os.path.exists(current_path) and os.path.isdir(parent_path):
            try:
                path_contents = os.listdir(parent_path)
            except OSError:
                logger.error("Can't read contents of %s", parent_path)
                path_contents = []
            for filename in path_contents:
                if filename.lower() == part.lower():
                    current_path = os.path.join(parent_path, filename)
                    break

    # Only return the path if we got the same number of elements
    if len(parts) == len(current_path.strip("/").split("/")):
        return current_path
    # otherwise return original path
    return path


def get_pids_using_file(path: str) -> set[str]:
    """Return a set of pids using file `path`."""
    if not os.path.exists(path):
        logger.error("Can't return PIDs using non existing file: %s", path)
        return set()

    fuser_path = find_executable("fuser")
    if not fuser_path:
        logger.warning("fuser not available, please install psmisc")
        return set()
    fuser_output = execute([fuser_path, path], quiet=True, timeout=10)
    return set(fuser_output.split())


def reverse_expanduser(path: str) -> str:
    """Replace '/home/username' with '~' in given path."""
    if not path:
        return path
    user_path = os.path.expanduser("~")
    if path.startswith(user_path):
        path = path[len(user_path) :].strip("/")
        return "~/" + path
    return path


def path_contains(parent: str | None, child: str | None, resolve_symlinks: bool = False) -> bool:
    """Tests if a child path is actually within a parent directory
    or a subdirectory of it. Resolves relative paths, and ~, and
    optionally symlinks."""

    if parent is None or child is None:
        return False

    resolved_parent = Path(os.path.abspath(os.path.expanduser(parent)))
    resolved_child = Path(os.path.abspath(os.path.expanduser(child)))

    if resolve_symlinks:
        resolved_parent = resolved_parent.resolve()
        resolved_child = resolved_child.resolve()

    return resolved_child == resolved_parent or resolved_parent in resolved_child.parents


def path_exists(path: str | None, check_symlinks: bool = False, exclude_empty: bool = False) -> bool:
    """Wrapper around system.path_exists that doesn't crash with empty values

    Params:
        path (str): File to the file to check
        check_symlinks (bool): If the path is a broken symlink, return False
        exclude_empty (bool): If true, consider 0 bytes files as non existing
    """
    if not path:
        return False
    if path.startswith("~"):
        path = os.path.expanduser(path)
    if os.path.exists(path):
        if exclude_empty:
            return os.stat(path).st_size > 0
        return True
    if os.path.islink(path):
        logger.warning("%s is a broken link", path)
        return not check_symlinks
    return False


def create_symlink(source: str, destination: str) -> None:
    """Create a symlink from source to destination.
    If there is already a symlink at the destination and it is broken, it will be deleted."""
    is_directory = os.path.isdir(source)
    if os.path.islink(destination) and not os.path.exists(destination):
        logger.warning("Deleting broken symlink %s", destination)
        os.remove(destination)
    try:
        os.symlink(source, destination, target_is_directory=is_directory)
    except OSError:
        logger.error("Failed linking %s to %s", source, destination)


def reset_library_preloads() -> None:
    """Remove library preloads from environment"""
    for key in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        if os.environ.pop(key, None):
            logger.debug("Removed %s from environment", key)


def get_existing_parent(path: str) -> str | None:
    """Return the 1st existing parent for a folder (or itself if the path
    exists and is a directory). returns None, when none of the parents exists.
    """
    if path == "":
        return None
    if os.path.exists(path) and not os.path.isfile(path):
        return path
    return get_existing_parent(os.path.dirname(path))


def update_desktop_icons() -> None:
    """Update Icon for GTK+ desktop manager
    Other desktop manager icon cache commands must be added here if needed
    """
    if can_find_executable("gtk-update-icon-cache"):
        for data_dir in (GLib.get_user_data_dir(), settings.RUNTIME_DIR):
            icon_dir = os.path.join(data_dir, "icons/hicolor")
            # Large icon folders can take a while, and an outdated cache is only a cosmetic problem
            execute(["gtk-update-icon-cache", "-tf", icon_dir], quiet=True, timeout=30)


def get_disk_size(path: str) -> int:
    """Return the disk size in bytes of a file or folder"""

    def get_file_size(file_path: str) -> int:
        return os.stat(file_path).st_size

    if os.path.isfile(path):
        return get_file_size(path)

    total_size = 0
    for base, _dirs, files in os.walk(path):
        paths = [os.path.join(base, f) for f in files]
        total_size += sum(get_file_size(p) for p in paths if os.path.isfile(p) and not os.path.islink(p))
    return total_size


def get_locale_list() -> list[str]:
    """Return list of available locales"""
    try:
        completed = subprocess.run(["locale", "-a"], stdout=subprocess.PIPE, timeout=5)
        locales = completed.stdout.decode("ASCII").split()  # locale names use only ascii characters
    except (FileNotFoundError, subprocess.TimeoutExpired) as ex:
        # Offer at least the locale in use, so that the user can still select it
        logger.warning("Unable to list the available locales: %s", ex)
        lang = os.environ.get("LANG", "")
        if lang:
            locales = [lang]
        else:
            locales = []
    return locales


def get_running_pid_list() -> list[int]:
    """Return the list of PIDs from processes currently running"""
    return [int(p) for p in os.listdir("/proc") if p[0].isdigit()]


def get_mounted_discs() -> list[str | None]:
    """Return a list of mounted discs and ISOs

    :rtype: list of Gio.Mount
    """
    volumes = Gio.VolumeMonitor.get()
    drives = []

    for mount in volumes.get_mounts():
        volume = mount.get_volume()
        if volume:
            device = volume.get_identifier("unix-device")
            if not device:
                logger.debug("No device for mount %s", mount.get_name())
                continue

            # Device is a disk drive or ISO image
            if "/dev/sr" in device or "/dev/loop" in device:
                drives.append(mount.get_root().get_path())
    return drives


def find_mount_point(path: str) -> str:
    """Return the mount point a file is located on"""
    path = os.path.abspath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def set_keyboard_layout(layout: str) -> None:
    """Set the keyboard layout of the X server, like 'setxkbmap <layout> -print | xkbcomp - $DISPLAY'.
    The two commands run one after the other, so that each can have its own timeout."""
    setxkbmap_command = ["setxkbmap", "-model", "pc101", layout, "-print"]
    xkbcomp_command = ["xkbcomp", "-", os.environ.get("DISPLAY", ":0")]
    keymap = execute(setxkbmap_command, timeout=5)
    if not keymap:
        logger.error("Unable to get the '%s' keyboard layout from setxkbmap", layout)
        return
    try:
        # execute() strips the output, so put back the newline that ends the keymap
        subprocess.run(xkbcomp_command, input=keymap + "\n", text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as ex:
        logger.error("Unable to set the keyboard layout: %s", ex)
