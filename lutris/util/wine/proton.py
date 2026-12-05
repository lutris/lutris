"""Utility module to deal with Proton and umu"""

import glob
import json
import os
import re
import tempfile
import time
from collections.abc import Generator
from gettext import gettext as _
from typing import TYPE_CHECKING

from lutris import settings
from lutris.exceptions import MissingExecutableError
from lutris.monitored_command import RUNNING_COMMANDS
from lutris.util import cache_single, system
from lutris.util.http import Request
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import logger
from lutris.util.steam.config import get_steamapps_dirs
from lutris.util.strings import get_natural_sort_key, human_size

if TYPE_CHECKING:
    from lutris.game import Game

DEFAULT_GAMEID = "umu-default"

# umu's game database names some stores differently from the Lutris services for them
UMU_STORE_NAMES = {"humblebundle": "humble", "ea_app": "ea"}

GE_PROTON_RELEASE_URL = "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/releases/tags/%s"

# A GE-Proton release tag such as 'GE-Proton11-7'; unlike the lower-case 'ge-proton'
# sentinel, this pins one specific build.
_GE_PROTON_TAG_RE = re.compile(r"^GE-Proton\d+-\d+$")

# Matches a umu log line such as
#   [umu.umu_proton:348] INFO: Downloading GE-Proton10-34.tar.gz...
_UMU_LOG_LINE_RE = re.compile(r"\[umu\.[\w_]+:\d+\]\s+(?:INFO|WARNING|ERROR):\s+(.+)")

# Logged instead of 'Downloading ...' when umu picks up a download that was
# interrupted earlier, e.g. "Found 'GE-Proton10-34.tar.gz.parts' in cache, resuming..."
_UMU_RESUME_RE = re.compile(r"^Found '(.+?)(?:\.parts)?' in cache, resuming")


class UmuLaunchStatusParser:
    """Scans umu's stdout for runtime setup progress and pushes it onto a
    Game's launch_status. The game appears frozen on 'Launching' while umu
    fetches GE-Proton / the sniper runtime; this surfaces the current step
    to the UI. MonitoredCommand delivers raw read chunks rather than whole
    lines, so the parser buffers partial lines across calls."""

    def __init__(self, game: "Game"):
        self.game = game
        self._buffer = ""

    def __call__(self, line: str) -> None:
        # MonitoredCommand delivers raw read chunks, not individual lines,
        # so this may contain zero, one, or many newlines.
        data = self._buffer + line
        lines = data.split("\n")
        self._buffer = lines[-1]
        for complete_line in lines[:-1]:
            self._process_line(complete_line)

    def _process_line(self, line: str) -> None:
        match = _UMU_LOG_LINE_RE.search(line)
        if not match:
            return
        message = match.group(1).strip()
        # "Using <Proton>" is logged at the end of umu's setup phase, right
        # before it hands off to Proton — clear any pending status then.
        if message.startswith("Using "):
            self.game.launch_status = ""
            return
        resume = _UMU_RESUME_RE.match(message)
        if resume:
            self.game.launch_progress_text_function = get_umu_download_progress_text
            self.game.launch_status = _("Resuming download of %s...") % resume.group(1)
            return
        # Only the user-meaningful progress messages — skip lock acquisition,
        # version chatter, env dumps, etc.
        if message.startswith(("Downloading ", "Extracting ", "Checking updates")):
            # umu logs nothing while a download runs, so for downloads let the
            # UI poll the size of the partial file instead.
            if message.startswith("Downloading "):
                self.game.launch_progress_text_function = get_umu_download_progress_text
            else:
                self.game.launch_progress_text_function = None
            self.game.launch_status = message


# A partial download that hasn't grown for this long is assumed not to be umu's
# current download (e.g. left over from an interrupted run).
_UMU_DOWNLOAD_STALE_SECONDS = 30


def get_umu_download_size() -> int | None:
    """Return the size in bytes of the file umu is downloading right now, or
    None if no download is found.

    umu writes downloads as '<name>.parts' inside a fresh mkdtemp() directory,
    either in the system temp dir (when it is a large enough tmpfs) or under
    $XDG_CACHE_HOME/umu (a hidden '.tmp*' directory, or 'tmp*' when resuming
    a cached partial). The newest recently-written one is taken to be it."""
    cache_home = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    umu_cache = os.path.join(cache_home, "umu")
    patterns = (
        os.path.join(tempfile.gettempdir(), "tmp*", "*.parts"),
        os.path.join(umu_cache, ".tmp*", "*.parts"),
        os.path.join(umu_cache, "tmp*", "*.parts"),
    )
    newest = None
    for pattern in patterns:
        for path in glob.glob(pattern):
            try:
                stat = os.stat(path)
            except OSError:
                continue  # finished and renamed between glob and stat
            if newest is None or stat.st_mtime > newest.st_mtime:
                newest = stat
    if newest is None or time.time() - newest.st_mtime > _UMU_DOWNLOAD_STALE_SECONDS:
        return None
    return newest.st_size


def get_umu_download_progress_text() -> str:
    """Bytes umu has downloaded so far, formatted for a progress bar; empty if unknown.

    This is polled by the UI while the launch progress box is shown; an
    exception there would stop the box from updating (and from going away), so
    any failure here just means no size is shown."""
    try:
        size = get_umu_download_size()
    except Exception as ex:
        logger.warning("Unable to read umu download size: %s", ex)
        return ""
    return human_size(size) if size else ""


def is_proton_version(version: str | None) -> bool:
    """True if the version indicated specifies a Proton version of Wine; these
    require special handling. This does not recognize the special 'ge-proton' version
    found in configurations; this must be specially  handled elsewhere."""
    return find_proton_version(version) is not None


def find_proton_version(version: str | None) -> str | None:
    """Return the name under which a Proton version is installed, or None if it isn't.

    GE-Proton 11 and later install into '<tag>-<arch>' folders, but GE-Proton versions
    are normalized to the bare release tag, so the version matches either name."""
    if not version:
        return None
    proton_versions = get_proton_versions()
    for candidate in (version, "%s-%s" % (version, LINUX_SYSTEM.arch)):
        if candidate in proton_versions:
            return candidate
    return None


def is_ge_proton_release(version: str | None) -> bool:
    """True if the version is a GE-Proton release tag, which can be downloaded from
    GitHub when it isn't installed. This excludes the 'ge-proton' sentinel."""
    return bool(version and _GE_PROTON_TAG_RE.match(version))


def is_umu_path(path: str | None) -> bool:
    """True if the path given actually runs Umu; this will run Proton-Wine in turn,
    but can be directed to particular Proton implementation by setting the env-var
    PROTONPATH, but if this is omitted it will default to the latest Proton it
    downloads."""
    return bool(path and (path.endswith("/umu_run.py") or path.endswith("/umu-run")))


def is_proton_path(wine_path: str | None) -> bool:
    """True if the path given actually runs Umu; this will run Proton-Wine in turn,
    but can be directed to particular Proton implementation by setting the env-var
    PROTONPATH, but if this is omitted it will default to the latest Proton it
    downloads.

    This function may be given the wine root directory or a file within such as
    the wine executable and will return true for either."""
    if not wine_path:
        return True
    for candidate_wine_path in get_proton_versions().values():
        if system.path_contains(candidate_wine_path, wine_path):
            return True
    return False


def is_wine_only_prefix(prefix_path: str | None) -> bool:
    """True if prefix_path holds a Wine prefix that Proton has never run in; umu and
    Proton leave 'tracked_files' and 'version' files in the prefixes they manage."""
    if not prefix_path or not system.path_exists(os.path.join(prefix_path, "user.reg")):
        return False
    return not any(system.path_exists(os.path.join(prefix_path, name)) for name in ("tracked_files", "version"))


@cache_single
def get_umu_path() -> str:
    """Returns the path to the Umu launch script, which can be run to execute
    a Proton version. It can supply a default Proton, but if the env-var PROTONPATH
    is set this will direct it to a specific Proton installation.

    The path that this returns will be considered an Umu path by is_umu_path().

    If this script can't be found this will raise MissingExecutableError."""

    # 'umu-run' is normally the entry point, and is a zipapp full of Python code. But
    # We used to ship a directory of loose files, and the entry point then is 'umu_run.py'
    entry_points = ["umu-run", "umu_run.py"]

    custom_path = settings.read_setting("umu_path")
    if custom_path:
        for entry_point in entry_points:
            entry_path = os.path.join(custom_path, entry_point)
            if system.path_exists(entry_path):
                return entry_path

    # We only use 'umu-run' when searching the path since that's the command
    # line entry point.
    if system.can_find_executable("umu-run"):
        return system.find_required_executable("umu-run")
    path_candidates = (
        "/app/share",  # prioritize flatpak due to non-rolling release distros
        "/usr/local/share",
        "/usr/share",
        "/opt",
        settings.RUNTIME_DIR,
    )
    for path_candidate in path_candidates:
        for entry_point in entry_points:
            entry_path = os.path.join(path_candidate, "umu", entry_point)
            if system.path_exists(entry_path):
                return entry_path
    raise MissingExecutableError("Install umu to use Proton")


def get_proton_wine_files_dir(version: str) -> str | None:
    """Get the directory holding the Wine files of the specified Proton version; this is
    the directory containing 'bin', which older builds call 'dist' and newer ones 'files'.
    Returns None if the version isn't installed or ships no wine executable."""
    installed_version = find_proton_version(version)
    proton_path = get_proton_versions()[installed_version] if installed_version else None
    if proton_path:
        for files_dir in ("dist", "files"):
            files_path = os.path.join(proton_path, files_dir)
            if os.path.exists(os.path.join(files_path, "bin/wine")):
                return files_path

    return None


def get_proton_wine_path(version: str) -> str:
    """Get the wine path for the specified proton version"""
    files_path = get_proton_wine_files_dir(version)
    if files_path:
        return os.path.join(files_path, "bin/wine")

    raise MissingExecutableError(_("Proton version '%s' is missing its wine executable and can't be used.") % version)


def get_proton_path_by_path(wine_path: str) -> str:
    # Split the path to get the directory containing the file
    directory_path = os.path.dirname(wine_path)

    # Navigate up two levels to reach the version directory
    version_directory = os.path.dirname(os.path.dirname(directory_path))

    return version_directory


def list_proton_versions() -> list[str]:
    """Return the list of Proton versions installed in Steam, in sorted order."""
    return sorted(get_proton_versions().keys(), key=get_natural_sort_key, reverse=True)


@cache_single
def get_proton_versions() -> dict[str, str]:
    """Return the dict of Proton versions installed in Steam, which is cached.
    The keys are the versions, and the values are the paths to those versions,
    which are their wine-paths."""
    try:
        # We can only use a Proton install via the Umu launcher script.
        _ = get_umu_path()
    except MissingExecutableError:
        return {}

    versions = dict()
    for proton_path in _iter_proton_locations():
        if os.path.isdir(proton_path):
            for version in os.listdir(proton_path):
                if version not in versions:
                    wine_path = os.path.join(proton_path, version)
                    if os.path.isfile(os.path.join(wine_path, "proton")):
                        versions[version] = wine_path
    return versions


def _iter_proton_locations() -> Generator[str, None, None]:
    """Iterate through all potential Proton locations"""
    yield settings.WINE_DIR
    yield get_steam_compat_dir()

    try:
        steamapp_dirs = get_steamapps_dirs()
    except Exception:
        return  # in case of corrupt or unreadable Steam configuration files!

    for path in [os.path.join(p, "common") for p in steamapp_dirs]:
        yield path

    for path in [os.path.join(p, "") for p in steamapp_dirs]:
        yield path


def get_steam_compat_dir() -> str:
    """Return the compatibilitytools.d folder where Steam and umu keep Proton builds;
    this is where Lutris installs the GE-Proton releases it downloads. Like umu, this
    follows the host's data folder when running as a Flatpak."""
    data_home_var = "HOST_XDG_DATA_HOME" if LINUX_SYSTEM.is_flatpak() else "XDG_DATA_HOME"
    data_home = os.environ.get(data_home_var) or os.path.expanduser("~/.local/share")
    return os.path.join(data_home, "Steam", "compatibilitytools.d")


def get_ge_proton_release_urls(tag: str) -> tuple[str, str] | None:
    """Return the URLs of the archive and SHA-512 checksum of a GE-Proton release for
    this system's architecture, or None if the release has no build for it.

    GE-Proton 11 and later name their builds '<tag>-<arch>.tar.gz'; older releases
    only shipped an x86_64 build named '<tag>.tar.gz'."""
    release = Request(GE_PROTON_RELEASE_URL % tag).get().json
    assets = {asset["name"]: asset["browser_download_url"] for asset in release.get("assets", [])}
    build_names = ["%s-%s" % (tag, LINUX_SYSTEM.arch)]
    if LINUX_SYSTEM.arch == "x86_64":
        build_names.append(tag)
    for build_name in build_names:
        archive_url = assets.get(build_name + ".tar.gz")
        checksum_url = assets.get(build_name + ".sha512sum")
        if archive_url and checksum_url:
            return archive_url, checksum_url
    return None


def get_ge_proton_checksum(checksum_url: str) -> str:
    """Return the SHA-512 digest from a GE-Proton '.sha512sum' file, which is in
    sha512sum's '<digest>  <file name>' format, or "" if the file is empty."""
    fields = Request(checksum_url).get().text.split()
    return fields[0] if fields else ""


def get_umu_folders_path(env: dict[str, str]) -> str:
    """Return where Umu should keep its own folders, or "" to leave it to Umu.

    Umu decides where to download its runtime and Proton builds from
    XDG_DATA_HOME (HOST_XDG_DATA_HOME under Flatpak), falling back to
    $HOME/.local/share. Players override those per game to keep save files out
    of their home directory, which also sends Umu's downloads there: the runtime
    is fetched again for every game, into directories the game was never meant
    to own. UMU_FOLDERS_PATH moves Umu's folders back without touching what the
    game itself sees.
    """
    # Umu keys this off "container=flatpak", which the sandbox sets alongside
    # the /.flatpak-info that LINUX_SYSTEM looks for.
    data_home_var = "HOST_XDG_DATA_HOME" if LINUX_SYSTEM.is_flatpak() else "XDG_DATA_HOME"
    overridden = any(var in env and env[var] != os.environ.get(var) for var in (data_home_var, "HOME"))
    if not overridden:
        return ""

    lutris_data_home = os.environ.get(data_home_var)
    if not lutris_data_home:
        lutris_home = os.environ.get("HOME")
        if not lutris_home:
            return ""
        lutris_data_home = os.path.join(lutris_home, ".local", "share")
    return lutris_data_home


def update_proton_env(wine_path: str, env: dict[str, str], game_id: str = DEFAULT_GAMEID, umu_log: str = "") -> None:
    """Add various env-vars to an 'env' dict for use by Proton and Umu; this won't replace env-vars, so they can still
    be pre-set before we get here. This sets the PROTONPATH so the Umu launcher will know what Proton to use,
    and the WINEARCH to win64, which is what we expect Proton to always be. GAMEID is required, but we'll use a default
    GAMEID if you don't pass one in.

    This also propagates LC_ALL to HOST_LC_ALL, if LC_ALL is set."""

    if "PROTONPATH" not in env:
        if is_umu_path(wine_path):
            env["PROTONPATH"] = "GE-Proton"
        else:
            env["PROTONPATH"] = get_proton_path_by_path(wine_path)

    if "GAMEID" not in env:
        env["GAMEID"] = game_id

    if "UMU_LOG" not in env and umu_log:
        env["UMU_LOG"] = umu_log

    if "WINEARCH" not in env:
        env["WINEARCH"] = "win64"

    if "PROTON_VERB" not in env:
        # Proton fixes are only applied with waitforexitandrun, so we want to use that
        # but only if we're the first process start - the next concurrent process should
        # use run so it does not wait.
        prefix = env.get("WINEPREFIX")
        if prefix and prefix in (c.env.get("WINEPREFIX") for c in RUNNING_COMMANDS):
            env["PROTON_VERB"] = "runinprefix"  # do *not* re-initialize a running prefix!
        else:
            env["PROTON_VERB"] = "waitforexitandrun"  # does full initialization with proton-fixes

    if "UMU_FOLDERS_PATH" not in env:
        umu_folders_path = get_umu_folders_path(env)
        if umu_folders_path:
            env["UMU_FOLDERS_PATH"] = umu_folders_path

    locale = env.get("LC_ALL")
    host_locale = env.get("HOST_LC_ALL")
    if locale and not host_locale:
        env["HOST_LC_ALL"] = locale


def get_game_id(game, env) -> str:
    if not game:
        return DEFAULT_GAMEID

    game_id = env.get("UMU_ID")
    if game_id:
        return game_id

    games_path = os.path.join(settings.RUNTIME_DIR, "umu-games/umu-games.json")

    if not os.path.exists(games_path):
        return DEFAULT_GAMEID

    with open(games_path, "r", encoding="utf-8") as games_file:
        umu_games = json.load(games_file)

    store = UMU_STORE_NAMES.get(game.service, game.service)
    for umu_game in umu_games:
        if umu_game["store"] and umu_game["store"] == store and umu_game["appid"] == game.appid:
            return umu_game["umu_id"]
    return DEFAULT_GAMEID
