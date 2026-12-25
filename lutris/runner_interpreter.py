"""Transform runner parameters to data usable for runtime execution"""

import os
import shlex
import stat
import subprocess

from lutris.util import cache_single, system
from lutris.util.graphics.gpu import get_gpus
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import logger
from lutris.util.steam_runtime import get_runtime_command, get_runtime_env


def get_mangohud_conf(system_config):
    """Return correct launch arguments and environment variables for Mangohud."""
    # The environment variable should be set to 0 on gamescope, otherwise the game will crash
    if system_config.get("gamescope"):
        return None, None
    if system_config.get("mangohud") and system.can_find_executable("mangohud"):
        return ["mangohud"], {"MANGOHUD": "1", "MANGOHUD_DLSYM": "1"}
    return None, None


def get_launch_parameters(runner, gameplay_info):
    system_config = runner.system_config
    launch_arguments = gameplay_info["command"]
    env = {}

    # The game itself runs in the runtime container; the tools that wrap it stay outside
    runtime = runner.get_runtime()
    game_ld_library_path = gameplay_info.get("ld_library_path")
    library_paths = game_ld_library_path.split(os.pathsep) if game_ld_library_path else []
    library_paths += runner.get_library_paths()
    if runtime.is_container:
        launch_arguments = get_runtime_command(runtime, launch_arguments, library_paths)
        library_paths = []

    # MangoHud
    if runner.name == "steam":
        logger.info(
            "Do not enable Mangodhud for Steam games in Lutris."
            "Edit the launch options in Steam and set them to mangohud %%command%%"
        )
    else:
        mango_args, mango_env = get_mangohud_conf(system_config)
        if mango_args:
            launch_arguments = mango_args + launch_arguments
            env.update(mango_env)

    prefix_command = system_config.get("prefix_command") or ""
    if prefix_command:
        launch_arguments = shlex.split(os.path.expandvars(prefix_command)) + launch_arguments

    single_cpu = system_config.get("single_cpu") or False
    if single_cpu:
        limit_cpu_count = system_config.get("limit_cpu_count")
        if limit_cpu_count and limit_cpu_count.isnumeric():
            limit_cpu_count = int(limit_cpu_count)
        else:
            limit_cpu_count = 1

        limit_cpu_count = max(1, limit_cpu_count)
        logger.info("The game will run on %d CPU core(s)", limit_cpu_count)
        launch_arguments.insert(0, "0-%d" % (limit_cpu_count - 1))
        launch_arguments.insert(0, "-c")
        launch_arguments.insert(0, "taskset")

    env.update(runner.get_env())
    env.update(get_runtime_env(runtime))

    env.update(gameplay_info.get("env") or {})

    # Set environment variables dependent on gameplay info

    # LD_PRELOAD
    ld_preload = gameplay_info.get("ld_preload")
    if ld_preload:
        env["LD_PRELOAD"] = ld_preload

    # LD_LIBRARY_PATH
    if library_paths:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [*library_paths, env.get("LD_LIBRARY_PATH")]))

    # Feral gamemode
    gamemode = system_config.get("gamemode") and LINUX_SYSTEM.gamemode_available()
    if gamemode:
        launch_arguments.insert(0, "gamemoderun")

    # Gamescope
    has_gamescope = system_config.get("gamescope") and system.can_find_executable("gamescope")
    if has_gamescope:
        launch_arguments = get_gamescope_args(launch_arguments, system_config)
        if system_config.get("gamescope_hdr"):
            env["DXVK_HDR"] = "1"

    return launch_arguments, env


def get_gamescope_args(launch_arguments, system_config):
    """Insert gamescope at the start of the launch arguments"""
    launch_arguments.insert(0, "--")
    if system_config.get("gamescope_force_grab_cursor"):
        launch_arguments.insert(0, "--force-grab-cursor")
    if system_config.get("gamescope_fsr_sharpness"):
        launch_arguments.insert(0, system_config["gamescope_fsr_sharpness"])
        launch_arguments.insert(0, "--fsr-sharpness")
        launch_arguments[0:0] = _get_gamescope_fsr_option()
    if system_config.get("gamescope_flags"):
        gamescope_flags = shlex.split(system_config["gamescope_flags"])
        launch_arguments = gamescope_flags + launch_arguments
    if system_config.get("gamescope_window_mode"):
        gamescope_window_mode = system_config["gamescope_window_mode"]
        launch_arguments.insert(0, gamescope_window_mode)
    if system_config.get("gamescope_fps_limiter"):
        gamescope_fps_limiter = system_config["gamescope_fps_limiter"]
        launch_arguments.insert(0, gamescope_fps_limiter)
        launch_arguments.insert(0, "-r")
    if system_config.get("gamescope_output_res"):
        output_width, output_height = system_config["gamescope_output_res"].lower().split("x")
        launch_arguments.insert(0, output_height)
        launch_arguments.insert(0, "-H")
        launch_arguments.insert(0, output_width)
        launch_arguments.insert(0, "-W")
    if system_config.get("gamescope_game_res"):
        game_width, game_height = system_config["gamescope_game_res"].lower().split("x")
        launch_arguments.insert(0, game_height)
        launch_arguments.insert(0, "-h")
        launch_arguments.insert(0, game_width)
        launch_arguments.insert(0, "-w")
    gpus = get_gpus()
    if len(gpus) > 1 and system_config.get("gpu") in gpus:
        gpu = gpus[system_config["gpu"]]
        launch_arguments.insert(0, gpu.pci_id)
        launch_arguments.insert(0, "--prefer-vk-device")
    if system_config.get("gamescope_hdr"):
        launch_arguments.insert(0, "--hdr-enabled")
    if system_config.get("mangohud"):
        launch_arguments.insert(0, "--mangoapp")
    launch_arguments.insert(0, "gamescope")
    return launch_arguments


def _get_gamescope_fsr_option():
    """Returns a list containing the arguments to insert to trigger FSR in gamescope."""
    try:
        return _detect_gamescope_fsr_option()
    except subprocess.TimeoutExpired as ex:
        # Current versions exit if they are given the old trigger, so the new one is the better
        # guess. This is not cached, so we ask gamescope again for the next game.
        logger.warning("Unable to check which FSR option gamescope has: %s", ex)
        return ["-F", "fsr"]


@cache_single
def _detect_gamescope_fsr_option():
    """Finds out how to trigger FSR in the installed gamescope;
    this changes in later versions, so we have to check the help output. There seems to be
    no way to query the version number more directly.

    Raises TimeoutExpired if gamescope doesn't answer. system.execute() would return an empty
    string instead, and a wrong answer would be cached until Lutris is restarted."""
    if system.can_find_executable("gamescope"):
        try:
            completed = subprocess.run(
                ["gamescope", "--help"],
                capture_output=True,
                text=True,
                errors="replace",
                env=system.get_environment(),
                timeout=5,
            )
        except OSError as ex:
            logger.error("Could not run gamescope: %s", ex)
        else:
            # '-F fsr' is the trigger in gamescope 3.12.
            if "-F, --filter" in completed.stdout + completed.stderr:
                return ["-F", "fsr"]

    # This is the old trigger, pre 3.12.
    return ["-U"]


def export_bash_script(runner, gameplay_info, script_path):
    """Convert runner configuration into a bash script"""
    runner.prelaunch()
    command, env = get_launch_parameters(runner, gameplay_info)
    # Override TERM otherwise the script might not run
    env["TERM"] = "xterm"
    script_content = "#!/bin/bash\n\n\n"

    script_content += "# Environment variables\n"

    for name, value in env.items():
        script_content += 'export %s="%s"\n' % (name, value)

    if "working_dir" in gameplay_info:
        script_content += "\n# Working Directory\n"
        script_content += "cd %s\n" % shlex.quote(gameplay_info["working_dir"])

    script_content += "\n# Command\n"
    script_content += " ".join([shlex.quote(c) for c in command])

    with open(script_path, "w", encoding="utf-8") as script_file:
        script_file.write(script_content)

    os.chmod(script_path, os.stat(script_path).st_mode | stat.S_IEXEC)
