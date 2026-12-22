"""Wine commands for installers"""

# pylint: disable=too-many-arguments

import os
import shlex
import tempfile
import time
from gettext import gettext as _
from typing import TYPE_CHECKING, cast

from lutris import runtime, settings
from lutris.config import LutrisConfig
from lutris.exceptions import MissingExecutableError
from lutris.monitored_command import MonitoredCommand
from lutris.runner_interpreter import get_prefix_command
from lutris.runners import import_runner
from lutris.runners.commands import register_runner_task
from lutris.util import linux, system
from lutris.util.log import logger
from lutris.util.shell import get_shell_command
from lutris.util.strings import split_arguments
from lutris.util.wine import proton
from lutris.util.wine.prefix import WinePrefixManager
from lutris.util.wine.wine import (
    WINE_DEFAULT_ARCH,
    WINE_DIR,
    detect_arch,
    get_overrides_env,
    get_real_executable,
    is_installed_systemwide,
    is_prefix_directory,
)

# These functions are called by name by installer scripts using the 'task' action;
# they can't safely be removed even if Lutris does not call them.

if TYPE_CHECKING:
    from lutris.runners.wine import wine


@register_runner_task
def set_regedit(
    path,
    key,
    value,
    type="REG_SZ",  # pylint: disable=redefined-builtin
    wine_path=None,
    prefix=None,
    arch=WINE_DEFAULT_ARCH,
    env=None,
):
    """Add keys to the windows registry.

    Path is something like HKEY_CURRENT_USER/Software/Wine/Direct3D
    """
    # we don't care about the value type when nulling, so just ignore it
    if value is None:
        logger.debug("value is Null, using - for value deletion.")
        formatted_value = {type: "-"}
    else:
        formatted_value = {
            "REG_SZ": '"%s"' % value,
            "REG_DWORD": "dword:" + value,
            "REG_BINARY": "hex:" + value.replace(" ", ","),
            # .reg files give these as hex(N), N being the type's number
            "REG_EXPAND_SZ": "hex(2):" + value,
            "REG_MULTI_SZ": "hex(7):" + value,
        }
    # Make temporary reg file. regedit reads an 8-bit file in the Windows ANSI
    # codepage, which would garble non-ASCII text; the UTF-16 format keeps it
    # intact, and its hex(2) and hex(7) data are UTF-16 too.
    reg_path = os.path.join(settings.CACHE_DIR, "winekeys.reg")
    with open(reg_path, "w", encoding="utf-16") as reg_file:
        reg_file.write('Windows Registry Editor Version 5.00\n\n[%s]\n"%s"=%s\n' % (path, key, formatted_value[type]))
    logger.debug("Setting [%s]:%s=%s", path, key, formatted_value[type])
    set_regedit_file(reg_path, wine_path=wine_path, prefix=prefix, arch=arch, env=env)
    os.remove(reg_path)


@register_runner_task
def set_regedit_file(
    filename, wine_path=None, prefix=None, arch=WINE_DEFAULT_ARCH, proton_verb=None, use_32_bit_regedit=False, env=None
):
    """Apply a regedit file to the Windows registry.

    In a 64-bit prefix, 32-bit and 64-bit programs see different keys under
    HKEY_LOCAL_MACHINE\\Software; the 32-bit ones are kept in Wow6432Node. A file
    goes where the regedit applying it would look, so use_32_bit_regedit is for
    keys that 32-bit programs must find."""
    regedit = "regedit"
    if arch == "win64" and use_32_bit_regedit:
        regedit = "C:\\windows\\syswow64\\regedit.exe"
    elif arch == "win64" and wine_path and system.path_exists(wine_path + "64"):
        # Older Wine builds ship a separate wine64; plain wine would run the
        # 32-bit regedit, which puts the keys in Wow6432Node.
        # See: https://github.com/lutris/lutris/issues/804
        wine_path = wine_path + "64"

    if not wine_path or proton.is_proton_path(wine_path):
        proton_verb = "run"

    wineexec(
        regedit,
        args="/S '%s'" % filename,
        wine_path=wine_path,
        prefix=prefix,
        arch=arch,
        blocking=True,
        env=env,
        proton_verb=proton_verb,
        use_command_prefix=False,  # a sandbox could hide the .reg file from regedit
    )


@register_runner_task
def delete_registry_key(key, wine_path=None, prefix=None, arch=WINE_DEFAULT_ARCH, proton_verb=None, env=None):
    """Deletes a registry key from a Wine prefix"""

    if not wine_path or proton.is_proton_path(wine_path):
        proton_verb = "run"

    wineexec(
        "regedit",
        args='/S /D "%s"' % key,
        wine_path=wine_path,
        prefix=prefix,
        arch=arch,
        blocking=True,
        env=env,
        proton_verb=proton_verb,
        use_command_prefix=False,  # this is Lutris' own change, like in set_regedit_file()
    )


def is_disallowed_fs(prefix):
    """
    Check prefix is create in file system that not support to create linux symlink

    Returns:
        bool: True if the prefix is on a disallowed filesystem or if the filesystem
              type cannot be determined, False otherwise.
    """

    # Need add more if needed
    disallowed_fs_types = {"exfat", "fat", "vfat", "msdos", "umsdos", "ncpfs", "iso9660"}

    if not os.path.exists(prefix):
        prefix = os.path.dirname(prefix)

    fs_type = linux.LinuxSystem().get_fs_type_for_path(prefix)
    if fs_type is None:
        return True
    logger.info("Creating a prefix in file system type: %s", fs_type)
    return fs_type in disallowed_fs_types


@register_runner_task
def create_prefix(
    prefix,
    wine_path=None,
    arch=WINE_DEFAULT_ARCH,
    overrides=None,
    install_gecko=None,
    install_mono=None,
    runner=None,
    env=None,
):
    """Create a new Wine prefix."""
    env = env or {}
    if overrides is None:
        overrides = {}
    if not prefix:
        raise ValueError("No Wine prefix path given")
    prefix = os.path.expanduser(prefix)
    logger.info("Creating a %s prefix in %s", arch, prefix)

    # Follow symlinks, don't delete existing ones as it would break some setups
    if os.path.islink(prefix):
        # A relative target is relative to the link's directory, not to ours
        prefix = os.path.join(os.path.dirname(prefix), os.readlink(prefix))

    if not runner:
        runner = import_runner("wine")(prefix=prefix, wine_arch=arch)

    # Wine does not allow creating a prefix in a parent directory that does not
    # exist. For example, if the prefix is /mnt/a/b/c/d but the parent directory
    # /mnt/a/b/c does not exist, it is not allowed.
    if not os.path.exists(os.path.dirname(prefix)):
        raise RuntimeError(_("Can't create prefix: Directory '%s' not found.") % os.path.dirname(prefix))

    if not os.path.exists(prefix):
        _stat = os.lstat(os.path.dirname(prefix))
    else:
        _stat = os.lstat(prefix)
    # Wine not allow to create prefix that not owned by user
    if _stat.st_uid != os.getuid() or _stat.st_mode & 0o700 != 0o700:
        raise RuntimeError(
            _(
                "'%s' must be owned by you, with full owner permissions. "
                + "Refusing to create a configuration directory there."
            )
            % prefix
        )

    if is_disallowed_fs(prefix):
        raise RuntimeError(_("Can't create the prefix on a file system that does not support Linux symbolic links."))

    if not wine_path:
        wine_path = runner.get_executable()

    logger.info("Winepath: %s", wine_path)

    if arch == "win32" and (proton.is_umu_path(wine_path) or proton.is_proton_path(wine_path)):
        logger.warning("Proton is not compatible with 32-bit prefixes, forcing win64")
        arch = "win64"

    # Copy this; everything below mutates 'wineenv', and system_config['env'] is the
    # runner's live configuration, not a snapshot of it.
    wineenv = dict(runner.system_config.get("env") or {})
    wineenv.update(
        {
            "WINEARCH": arch,
            "WINEPREFIX": prefix,
            "WINEDLLOVERRIDES": get_overrides_env(overrides),
        }
    )

    # Lutris-managed Wine builds bundle the Mono and Gecko installers next to the
    # 'bin' directory; point Wine at them so it installs from cache. System Wine
    # has no such bundle (the path would resolve to e.g. /usr/mono), so we leave
    # these unset and let Wine use its own default discovery (distro packages).
    wine_root = os.path.dirname(os.path.dirname(wine_path))
    mono_cache_dir = os.path.join(wine_root, "mono")
    gecko_cache_dir = os.path.join(wine_root, "gecko")
    if system.path_exists(mono_cache_dir):
        wineenv["WINE_MONO_CACHE_DIR"] = mono_cache_dir
    if system.path_exists(gecko_cache_dir):
        wineenv["WINE_GECKO_CACHE_DIR"] = gecko_cache_dir

    if install_gecko == "False":
        wineenv["WINE_SKIP_GECKO_INSTALLATION"] = "1"
    if install_mono == "False":
        wineenv["WINE_SKIP_MONO_INSTALLATION"] = "1"

    wineenv.update(env)

    if proton.is_umu_path(wine_path) or proton.is_proton_path(wine_path):
        # All proton path prefixes are created via Umu; if you aren't using
        # the default Umu, we'll use PROTONPATH to indicate what Proton is
        # to be used.
        wineenv["PROTON_VERB"] = "run"

        proton.update_proton_env(wine_path, wineenv)

        umu_command = MonitoredCommand([proton.get_umu_path(), "createprefix"], env=wineenv)
        umu_command.start()
    else:
        umu_command = None
        wineboot_path = os.path.join(os.path.dirname(wine_path), "wineboot")
        if not system.path_exists(wineboot_path):
            raise RuntimeError(
                _("No wineboot executable found in %s, your wine installation is most likely broken") % wine_path
            )

        system.execute([wineboot_path], env=wineenv)

    for loop_index in range(1000):
        time.sleep(0.5)
        # Checked before the files, so a Umu that exits in between can't pass for a crash.
        umu_exited = bool(umu_command and umu_command.game_process_has_exited)
        prefix_created = (
            system.path_exists(os.path.join(prefix, "user.reg"))
            and system.path_exists(os.path.join(prefix, "userdef.reg"))
            and system.path_exists(os.path.join(prefix, "system.reg"))
        )
        # Umu writes the registry files long before it is done, so we also wait for it to exit. Until then its
        # wineserver may still be running inside Umu's container, and a command that connects to it cannot open
        # anything that container did not mount, such as a setup file on another drive.
        # See https://github.com/lutris/lutris/issues/6892
        if not umu_command:
            if prefix_created:
                break
        elif umu_exited:
            if prefix_created:
                break
            raise RuntimeError(
                _(
                    "Umu exited unexpectedly during prefix creation (return code: %s). "
                    "Proton could not be set up; check that a Proton build is available "
                    "and that Lutris can reach the network."
                )
                % umu_command.return_code
            )
        if loop_index == 60:
            logger.warning("Wine prefix creation is taking longer than expected...")
    if not os.path.exists(os.path.join(prefix, "user.reg")):
        raise RuntimeError(_("No user.reg found after prefix creation in %s. The prefix is not valid.") % prefix)
    logger.info("%s Prefix created in %s", arch, prefix)
    prefix_manager = WinePrefixManager(prefix)
    prefix_manager.setup_defaults()


@register_runner_task
def winekill(prefix, arch=WINE_DEFAULT_ARCH, wine_path="", env=None, initial_pids=None, runner=None):
    """Kill processes in Wine prefix."""

    initial_pids = initial_pids or []
    if not env:
        # Callers that pass an env have the user's variables merged into it already;
        # when we build our own (the installer calls us with no env at all) we must
        # do the same, or settings like UMU_RUNTIME_UPDATE won't apply here.
        if not runner:
            runner = import_runner("wine")()
        env = dict(runner.system_config.get("env") or {})
        env.update({"WINEARCH": arch, "GAMEID": proton.DEFAULT_GAMEID})
        if prefix:
            env["WINEPREFIX"] = prefix
    env["PROTON_VERB"] = "runinprefix"  # must not block until the game exits, that would be sily!

    # An empty wine_path counts as a Proton path, so resolve it before we decide
    # what to run; otherwise we'd derive an empty PROTONPATH from it below.
    if not wine_path:
        if not runner:
            runner = import_runner("wine")()
        wine_path = runner.get_executable()

    if proton.is_umu_path(wine_path) or proton.is_proton_path(wine_path):
        command = [proton.get_umu_path(), "wineboot", "-k"]
        # Umu downloads its own default Proton when PROTONPATH is unset, so we must
        # always name the Proton we mean - even just to kill a prefix. Callers that
        # pass the game's env already have this set; those that don't (the installer's
        # revert path) would otherwise trigger a UMU-Proton download.
        proton.update_proton_env(wine_path, env)
    else:
        wine_root = os.path.dirname(wine_path)

        command = [os.path.join(wine_root, "wineserver"), "-k"]
        logger.debug("Killing all wine processes (%s) in prefix %s: %s", initial_pids, prefix, command)
    logger.debug(command)
    logger.debug(" ".join(command))
    system.execute(command, env=env, quiet=True)

    logger.debug("Waiting for wine processes to terminate")
    # Wineserver needs time to terminate processes
    num_cycles = 0
    while True:
        num_cycles += 1
        running_processes = [pid for pid in initial_pids if system.path_exists("/proc/%s" % pid)]

        if not running_processes:
            break
        if num_cycles > 20:
            logger.warning("Some wine processes are still running: %s", running_processes)
            break
        time.sleep(0.1)
    logger.debug("Done waiting.")


def use_lutris_runtime(wine_path, force_disable=False):
    """Returns whether to use the Lutris runtime.
    The runtime can be forced to be disabled, otherwise
    it's disabled automatically if Wine is installed system wide.
    """
    if proton.is_proton_path(wine_path):
        return False
    if force_disable or runtime.RUNTIME_DISABLED:
        return False
    if WINE_DIR in wine_path:
        return True
    if is_installed_systemwide():
        return False
    return True


@register_runner_task
def wineexec(
    executable: str,
    prefix: str | None,
    args: str = "",
    wine_path: str | None = None,
    arch: str = WINE_DEFAULT_ARCH,
    working_dir: str | None = None,
    winetricks_wine: str = "",
    blocking: bool = False,
    config: LutrisConfig | None = None,
    include_processes: list | None = None,
    exclude_processes: list | None = None,
    disable_runtime: bool = False,
    env: dict | None = None,
    overrides=None,
    runner: "wine | None" = None,
    proton_verb: str | None = None,
    use_command_prefix: bool = True,
):
    """
    Execute a Wine command.

    Args:
        executable (str): wine program to run, pass None to run wine itself
        prefix (str or None): path to the wine prefix to use; if None, Wine uses its default prefix
        args (str): program arguments
        wine_path (str): path to the wine version to use
        arch (str): wine architecture of the prefix
        working_dir (str): path to the working dir for the process
        winetricks_wine (str): path to the wine version used by winetricks
        blocking (bool): if true, do not run the process in a thread
        config (LutrisConfig): LutrisConfig object for the process context
        include_processes (list or str): list of process names to monitor (even when in an ignore list)
        exclude_processes (list or str): list of process names that should not be monitored
        runner (runner): the wine runner that carries the configuration to use
        use_command_prefix (bool): put the user's "Command prefix" option in front of the command;
            only meant to be turned off for Lutris' own changes to the registry

    Returns:
        Process results if the process is running in blocking mode or
        MonitoredCommand instance otherwise.
    """
    env = env or {}
    exclude_processes = exclude_processes or []
    include_processes = include_processes or []
    executable = str(executable) if executable else ""
    if isinstance(include_processes, str):
        include_processes = shlex.split(include_processes)
    if isinstance(exclude_processes, str):
        exclude_processes = shlex.split(exclude_processes)

    if not runner:
        runner = cast(type["wine"], import_runner("wine"))(prefix=prefix, working_dir=working_dir, wine_arch=arch)

    if not wine_path:
        wine_path = runner.get_executable()

        if not wine_path:  # to satisfy mypy really
            raise MissingExecutableError("The wine path could not be determined.")

    if arch == "win32" and (proton.is_umu_path(wine_path) or proton.is_proton_path(wine_path)):
        logger.warning("Proton is not compatible with 32-bit prefixes, forcing win64")
        arch = "win64"

    if not working_dir:
        if os.path.isfile(executable):
            working_dir = os.path.dirname(executable)

    real_executable, _args, working_dir = get_real_executable(executable, working_dir)
    if _args:
        # Running an .msi, .bat or .lnk takes arguments of its own, ahead of the caller's
        args = ('{} "{}" {}'.format(_args[0], _args[1], args)).strip()

    wineenv = {"WINEARCH": arch}
    if winetricks_wine and winetricks_wine is not wine_path and not proton.is_proton_path(wine_path):
        wineenv["WINE"] = winetricks_wine
    elif wine_path:
        wineenv["WINE"] = wine_path

    if prefix:
        wineenv["WINEPREFIX"] = prefix

    # Create prefix if necessary
    if arch not in ("win32", "win64"):
        arch = detect_arch(prefix, wine_path)
    if prefix and not is_prefix_directory(prefix):
        wine_bin = winetricks_wine if winetricks_wine and not proton.is_proton_path(wine_path) else wine_path
        create_prefix(prefix, wine_path=wine_bin, arch=arch, runner=runner, env=env)

    wine_system_config = config.system_config if config else runner.system_config
    disable_runtime = disable_runtime or wine_system_config["disable_runtime"]
    if use_lutris_runtime(wine_path=wineenv["WINE"], force_disable=disable_runtime) and not proton.is_proton_path(
        wine_path
    ):
        if WINE_DIR in wine_path:
            wine_root_path = os.path.dirname(os.path.dirname(wine_path))
        elif winetricks_wine and WINE_DIR in winetricks_wine:
            wine_root_path = os.path.dirname(os.path.dirname(winetricks_wine))
        else:
            wine_root_path = None
        wineenv["LD_LIBRARY_PATH"] = ":".join(
            runtime.get_paths(
                prefer_system_libs=wine_system_config["prefer_system_libs"],
                wine_path=wine_root_path,
            )
        )

    if overrides:
        wineenv["WINEDLLOVERRIDES"] = get_overrides_env(overrides)

    if proton_verb:
        wineenv["PROTON_VERB"] = proton_verb

    baseenv = runner.get_env(disable_runtime=disable_runtime)
    if proton.is_proton_path(wine_path):
        # The runner's environment describes the runner's *own* Wine version, which may be a
        # different Proton than the one we were asked to run (an installer script can pin one
        # while the runner config says 'ge-proton'). Drop it so update_proton_env() can derive
        # PROTONPATH from wine_path; an explicit PROTONPATH in 'env' still wins, below.
        baseenv.pop("PROTONPATH", None)
    baseenv.update(wineenv)
    baseenv.update(env)

    if proton.is_proton_path(wine_path):
        proton.update_proton_env(wine_path, baseenv)

    command_parameters = []
    if proton.is_proton_path(wine_path):
        command_parameters.append(proton.get_umu_path())
        if winetricks_wine and wine_path not in winetricks_wine and "winetricks" not in args:
            command_parameters.append("winetricks")
    else:
        command_parameters.append(wine_path)
    if real_executable:
        command_parameters.append(real_executable)
    command_parameters += split_arguments(args)

    prefix_command = get_prefix_command(wine_system_config)
    if use_command_prefix:
        # Users sandbox their games with this option (e.g. with firejail). Setup programs are
        # no more trustworthy than the games they install, so they must not run without it.
        command_parameters = prefix_command + command_parameters

    runner.prelaunch(executable)

    if blocking:
        # We collect stderr in a file rather than a pipe: wineserver keeps running with the
        # stderr it inherited from us, so a pipe would not reach EOF until wineserver times
        # out, adding seconds to every command.
        # We do want that wait if this command skips the user's command prefix: a sandboxed
        # program started next would share the wineserver and services left behind outside the
        # sandbox, and could have those services run things for it.
        wait_for_wineserver = bool(prefix_command) and not use_command_prefix
        with tempfile.TemporaryFile() as stderr_file:
            stdout, stderr = system.execute_with_error(
                command_parameters,
                env=baseenv,
                cwd=working_dir,
                stderr_file=None if wait_for_wineserver else stderr_file,
            )
        # Blocking commands aren't monitored, so nothing else would report what they said;
        # regedit in particular reports its failures here and still exits 0. This is debug
        # output because umu is very chatty, and only the rare failure is worth reading.
        for line in stdout.splitlines() + stderr.splitlines():
            logger.debug("%s: %s", executable or wine_path, line)
        return stdout

    command = MonitoredCommand(
        command_parameters,
        runner=runner,
        env=baseenv,
        cwd=working_dir,
        include_processes=include_processes,
        exclude_processes=exclude_processes,
    )
    command.start()
    return command


# pragma pylint: enable=too-many-locals


def find_winetricks(
    env: dict[str, str] | None = None, system_winetricks: bool = False
) -> tuple[str, str | None, dict[str, str]]:
    """Find winetricks path."""
    env = env or {}
    winetricks_path = os.path.join(settings.RUNTIME_DIR, "winetricks/winetricks")
    if system_winetricks or not system.path_exists(winetricks_path):
        winetricks_path = system.find_required_executable("winetricks")
        working_dir = None
    else:
        # We will use our own zenity if available, which is here, and it
        # also needs a data file in this directory. We have to set the
        # working_dir, so it will find the data file.
        working_dir = os.path.join(settings.RUNTIME_DIR, "winetricks")

        path = env.get("PATH", os.environ["PATH"])
        env["PATH"] = "%s:%s" % (working_dir, path)

    return (winetricks_path, working_dir, env)


@register_runner_task
def winetricks(
    app: str | None,
    prefix: str | None,
    arch: str = WINE_DEFAULT_ARCH,
    silent: bool = True,
    wine_path: str | None = None,
    config=None,
    env=None,
    disable_runtime=False,
    system_winetricks=False,
    runner=None,
    proton_verb=None,
):
    """Execute winetricks."""
    if not app:
        silent = False
        app = "--gui"
    args = app

    if wine_path and proton.is_proton_path(wine_path):
        protonfixes_path = os.path.join(proton.get_proton_path_by_path(wine_path), "protonfixes")
    else:
        protonfixes_path = None

    if protonfixes_path and os.path.exists(protonfixes_path):
        proton_verb = "waitforexitandrun"
        working_dir = None
        winetricks_wine = os.path.join(protonfixes_path, "winetricks")
        winetricks_path = wine_path
    elif not wine_path or proton.is_umu_path(wine_path):
        winetricks_wine = proton.get_umu_path()
        # Run Umu itself and let it find winetricks via the 'winetricks' verb. Name it
        # explicitly instead of leaving wineexec() to fall back on the default runner's
        # executable, which is only Umu by coincidence.
        winetricks_path = winetricks_wine
        args = "winetricks " + args
        proton_verb = "waitforexitandrun"
        working_dir = None
    else:
        if protonfixes_path:
            logger.warning(
                "winetricks: attempting to run on a Valve official Proton build; this may not work as expected."
            )
        winetricks_path, working_dir, env = find_winetricks(env, system_winetricks)
        # Run winetricks against the Wine version we were given (the one the installer
        # script selected, or the game's own runner), not the default Wine runner's.
        winetricks_wine = wine_path
        if arch not in ("win32", "win64"):
            arch = detect_arch(prefix, winetricks_wine)
        if str(silent).lower() in ("yes", "on", "true"):
            args = "-q " + args

    # Execute wineexec
    return wineexec(
        "",
        prefix=prefix,
        winetricks_wine=winetricks_wine,
        wine_path=winetricks_path,
        working_dir=working_dir,
        arch=arch,
        args=args,
        config=config,
        env=env,
        disable_runtime=disable_runtime,
        runner=runner,
        proton_verb=proton_verb,
    )


@register_runner_task
def winecfg(wine_path=None, prefix=None, arch=WINE_DEFAULT_ARCH, config=None, env=None, runner=None, proton_verb=None):
    """Execute winecfg."""

    if not wine_path:
        logger.debug("winecfg: Reverting to default wine")
        wine = import_runner("wine")
        wine_path = wine().get_executable()

    if proton.is_proton_path(wine_path):
        proton_verb = "waitforexitandrun"

    return wineexec(
        "winecfg.exe",
        prefix=prefix,
        winetricks_wine=wine_path,
        wine_path=wine_path,
        arch=arch,
        config=config,
        env=env,
        include_processes=["winecfg.exe"],
        runner=runner,
        proton_verb=proton_verb,
    )


@register_runner_task
def eject_disc(wine_path: str, prefix: str, proton_verb=None, arch: str = WINE_DEFAULT_ARCH, env=None):
    """Use Wine to eject a drive"""

    if proton.is_proton_path(wine_path):
        proton_verb = "run"
    wineexec("eject", prefix=prefix, wine_path=wine_path, args="-a", arch=arch, proton_verb=proton_verb, env=env)


@register_runner_task
def install_cab_component(cabfile, component, wine_path: str, prefix=None, arch=None, proton_verb=None, env=None):
    """Install a component from a cabfile in a prefix"""

    if proton.is_proton_path(wine_path):
        proton_verb = "run"
    # CabInstaller applies its registry files with set_regedit_file()
    from lutris.util.wine.cabinstall import CabInstaller

    CabInstaller(prefix, wine_path=wine_path, arch=arch).install(cabfile, component, proton_verb=proton_verb, env=env)


@register_runner_task
def open_wine_terminal(
    terminal: str | None,
    wine_path: str,
    prefix: str | None,
    working_dir: str,
    env: dict[str, str] | None,
    system_winetricks: bool,
):
    """Open a terminal with a shell set up to run Wine in 'prefix', in 'working_dir'. If
    'prefix' is None, Wine uses its default prefix."""
    winetricks_path, _working_dir, env = find_winetricks(env, system_winetricks)
    path_paths = [os.path.dirname(wine_path)]
    if proton.is_proton_path(wine_path):
        proton.update_proton_env(wine_path, env)
        umu_path = proton.get_umu_path()
        path_paths.insert(0, os.path.dirname(umu_path))
        wine_command = umu_path + " wine"
    else:
        wine_command = wine_path

    aliases = {
        "wine": wine_command,
        "winecfg": wine_command + "cfg",
        "wineserver": wine_command + "server",
        "wineboot": wine_command + "boot",
        "winetricks": winetricks_path,
    }
    if prefix:
        env["WINEPREFIX"] = prefix
    # Ensure scripts you run see the desired version of WINE too
    # by putting it on the PATH.

    path_paths.append(env.get("PATH", os.environ["PATH"]))
    path_paths = [p for p in path_paths if p]
    if path_paths:
        env["PATH"] = ":".join(path_paths)
    shell_command = get_shell_command(working_dir, env, aliases)
    terminal = terminal or linux.get_required_default_terminal()
    system.spawn([terminal, "-e", shell_command])
