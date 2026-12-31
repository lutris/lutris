import glob
import json
import os
import zlib

from lutris.util import system
from lutris.util.http import HTTPError, Request
from lutris.util.log import logger

GOG_CONTENT_SYSTEM_URL = "https://content-system.gog.com"
GOG_REQUEST_TIMEOUT = 10


def uses_gog_scummvm(product_id: str) -> bool:
    """True if the newest Windows build of a GOG game comes with GOG's ScummVM, as its
    build manifest says; GOG publishes it without the need to log in. False too if that
    can't be found out. Games that ship their own copy of ScummVM aren't recognized:
    they come with other ways to run them, which we aren't prepared for."""
    url = "%s/products/%s/os/windows/builds?generation=2" % (GOG_CONTENT_SYSTEM_URL, product_id)
    try:
        builds = Request(url, timeout=GOG_REQUEST_TIMEOUT).get().json
        if not builds.get("items"):
            return False
        build = builds["items"][0]
        content = Request(build["link"], timeout=GOG_REQUEST_TIMEOUT).get().content
        if build.get("generation") == 2:
            return "ScummVM" in (json.loads(zlib.decompress(content)).get("dependencies") or [])
        # Builds of the first generation have ScummVM as a redistributable depot
        depots = json.loads(content).get("product", {}).get("depots", [])
        return any(depot.get("redist") == "ScummVM" for depot in depots)
    except (HTTPError, ValueError, KeyError, zlib.error):
        logger.exception("Unable to find out whether GOG game %s uses ScummVM", product_id)
        return False


def get_gog_game_path(target_path):
    """Return the absolute path where a GOG game is installed"""
    gog_game_path = os.path.join(target_path, "drive_c/GOG Games/")
    if not os.path.exists(gog_game_path):
        logger.warning("No 'GOG Games' folder in %s", target_path)
        return None
    games = os.listdir(gog_game_path)
    if not games:
        logger.warning("No game found in %s", gog_game_path)
        return None
    if len(games) > 1:
        logger.warning("More than 1 game found, this is currently unsupported")
    return os.path.join(gog_game_path, games[0])


def get_gog_config(gog_game_path):
    """Extract runtime information such as executable paths from GOG files"""
    config_files = glob.glob(os.path.join(gog_game_path, "goggame-*.info"))
    if not config_files:
        logger.error("No config file found in %s", gog_game_path)
        return
    gog_config_path = config_files[0]
    with open(gog_config_path, encoding="utf-8") as gog_config_file:
        gog_config = json.loads(gog_config_file.read())
    return gog_config


def get_game_config(task, gog_game_path):
    def resolve_path(path):
        """GOG's paths are relative to the gog_game_path, not relative to each other,
        so we resolve them all to absolute paths and fix casing issues. If required,
        we'll replace backslashes with slashes."""
        resolved = system.fix_path_case(os.path.join(gog_game_path, path))
        if os.path.exists(resolved):
            return resolved

        fixed = path.replace("\\", "/")
        if fixed.startswith("/"):
            fixed = fixed[1:]
        resolved = system.fix_path_case(os.path.join(gog_game_path, fixed))
        if os.path.exists(resolved):
            return resolved

        logger.warning("GOG configuration path '%s' could not be resolved", path)
        return path

    config = {}
    if "path" not in task:
        return

    config["exe"] = resolve_path(task["path"])
    if task.get("workingDir"):
        config["working_dir"] = resolve_path(task["workingDir"])
    if task.get("arguments"):
        config["args"] = task["arguments"]
    if task.get("name"):
        config["name"] = task["name"]
    return config


def convert_gog_config_to_lutris(gog_config, gog_game_path):
    play_tasks = gog_config.get("playTasks", [])
    lutris_config = {"launch_configs": []}
    for task in play_tasks:
        config = get_game_config(task, gog_game_path)
        if not config:
            continue
        if task.get("isPrimary"):
            lutris_config.update(config)
        else:
            lutris_config["launch_configs"].append(config)
    return lutris_config


def get_gog_config_from_path(target_path):
    """Return the GOG configuration for a root path"""
    gog_game_path = get_gog_game_path(target_path)
    if gog_game_path:
        return get_gog_config(gog_game_path)


def find_gog_config_dir(install_dir):
    """Return the directory containing goggame-*.info files, or None.

    Windows installs place the .info file directly in the install root;
    Linux offline installs nest it under 'game/'; Linux depot installs nest
    it under '<gameName>/game/'. We check those locations and one level of
    subdirectories' 'game/' folders. We deliberately don't recurse further
    to avoid following symlink cycles inside any Wine prefix that may live
    under the install dir."""
    if not install_dir or not os.path.isdir(install_dir):
        return None

    def has_info(path):
        return os.path.isdir(path) and any(f.startswith("goggame-") and f.endswith(".info") for f in os.listdir(path))

    candidates = [install_dir, os.path.join(install_dir, "game")]
    for entry in os.listdir(install_dir):
        sub = os.path.join(install_dir, entry)
        if os.path.isdir(sub):
            candidates.extend([sub, os.path.join(sub, "game")])

    for candidate in candidates:
        if has_info(candidate):
            return candidate
    return None


def find_installed_product_ids(install_dir):
    """Return the GOG product IDs of all goggame-*.info files in the install.

    GOG writes one .info file per installed product (base game + each DLC),
    named goggame-<productId>.info. The returned set includes the base
    game's id; callers that only want DLCs should subtract it."""
    config_dir = find_gog_config_dir(install_dir)
    if not config_dir:
        return set()
    ids = set()
    for filename in os.listdir(config_dir):
        if filename.startswith("goggame-") and filename.endswith(".info"):
            product_id = filename[len("goggame-") : -len(".info")]
            if product_id.isdigit():
                ids.add(product_id)
    return ids


def apply_gog_config(installer):
    """Post-install hook: read GOG config from the install target and merge into the game script."""
    target_path = installer.interpreter.target_path
    if (
        (gog_config := get_gog_config_from_path(target_path))
        and (gog_game_path := get_gog_game_path(target_path))
        and "game" in installer.script
    ):
        lutris_config = convert_gog_config_to_lutris(gog_config, gog_game_path)
        installer.script["game"].update(lutris_config)
