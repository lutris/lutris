"""Bridge module for invoking heroic-gogdl.

gogdl is a tool from the Heroic Games Launcher project that downloads
GOG games directly from GOG's depot/CDN system. It is shipped as a
Lutris runtime component — the pre-built binary is downloaded and
updated via the standard runtime update system.

This module handles:
- Locating the gogdl binary from the runtime directory
- Auth token conversion between Lutris and gogdl formats
- Subprocess invocation with progress parsing
- Reading back refreshed tokens after gogdl operations
"""

import json
import os
import re
import signal
import subprocess
import threading
import time

from lutris import settings
from lutris.util.log import logger

# Where the runtime system installs gogdl
GOGDL_DIR = os.path.join(settings.RUNTIME_DIR, "gogdl")

# Auth config file written for gogdl
GOGDL_AUTH_PATH = os.path.join(settings.CACHE_DIR, "gogdl-auth.json")

# GOG client ID (same for both Lutris and gogdl)
GOG_CLIENT_ID = "46899977096215655"

# Regex to parse gogdl progress output
PROGRESS_RE = re.compile(
    r"= Progress: (?P<percent>[\d.]+) (?P<written>\d+)/(?P<total>\d+),"
    r" Running for: (?P<elapsed>\S+), ETA: (?P<eta>\S+)"
)
SPEED_RE = re.compile(r"\+ Download\t- (?P<raw_speed>[\d.]+) MiB/s \(raw\)")
# Outcome lines from the game download managers; the REDIST manager also says
# "Nothing to do", about redistributables only, so match on the logger name.
NOTHING_TO_DO_RE = re.compile(r"^\[(V1|V2|LINUX)\] INFO: (Nothing to do|All files look good)$")
BROKEN_FILES_RE = re.compile(r"^\[(V1|V2)\] INFO: Found (?P<count>\d+) broken files")


def _get_gogdl_binary():
    """Return the path to the gogdl binary from the runtime directory."""
    binary = os.path.join(GOGDL_DIR, "gogdl")
    if os.path.isfile(binary) and os.access(binary, os.X_OK):
        return binary
    raise FileNotFoundError(
        "gogdl runtime component not found. "
        "Please update your Lutris runtime (Preferences > Global Options > Update Runtime)."
    )


def _write_auth_config():
    """Read Lutris's GOG token and write it in gogdl's expected format."""
    from lutris.services.gog import GOGService

    service = GOGService()
    token = service.load_token()

    token_age = service.get_token_age()
    login_time = time.time() - token_age

    if token_age > 2600:
        service.request_token(refresh_token=token["refresh_token"])
        token = service.load_token()
        login_time = time.time()

    gogdl_auth = {
        GOG_CLIENT_ID: {
            "access_token": token["access_token"],
            "refresh_token": token["refresh_token"],
            "expires_in": token.get("expires_in", 3600),
            "loginTime": login_time,
        }
    }

    os.makedirs(os.path.dirname(GOGDL_AUTH_PATH), exist_ok=True)
    with open(GOGDL_AUTH_PATH, "w", encoding="utf-8") as f:
        json.dump(gogdl_auth, f)

    return GOGDL_AUTH_PATH


def _read_back_token():
    """After a gogdl invocation, check if the token was refreshed and
    update Lutris's token file accordingly."""
    if not os.path.exists(GOGDL_AUTH_PATH):
        return

    with open(GOGDL_AUTH_PATH, encoding="utf-8") as f:
        gogdl_auth = json.load(f)

    creds = gogdl_auth.get(GOG_CLIENT_ID)
    if not creds:
        return

    from lutris.services.gog import GOGService

    service = GOGService()
    try:
        current_token = service.load_token()
    except Exception:
        return

    if creds.get("access_token") != current_token.get("access_token"):
        updated_token = dict(current_token)
        updated_token["access_token"] = creds["access_token"]
        updated_token["refresh_token"] = creds["refresh_token"]
        updated_token["expires_in"] = creds.get("expires_in", 3600)
        with open(service.token_path, "w", encoding="utf-8") as f:
            json.dump(updated_token, f)
        logger.info("Updated Lutris GOG token from gogdl refresh")


def _build_command(command, game_id, path, platform="windows", lang=None, dlcs=None):
    """Build the gogdl command line arguments."""
    binary = _get_gogdl_binary()
    auth_path = _write_auth_config()

    cmd = [
        binary,
        "--auth-config-path",
        auth_path,
        command,
        str(game_id),
    ]

    if command != "info":
        cmd.extend(["--path", path])

    cmd.extend(["--platform", platform])

    if lang:
        cmd.extend(["--lang", lang])

    if dlcs is True:
        cmd.append("--with-dlcs")
    elif dlcs is False:
        cmd.append("--skip-dlcs")
    elif isinstance(dlcs, str) and dlcs:
        # `--dlcs <ids>` only filters which DLCs to include; gogdl still gates
        # on `--with-dlcs` before consulting ownership, so both must be passed.
        cmd.extend(["--with-dlcs", "--dlcs", dlcs])

    return cmd


class GogdlProgress:
    """Tracks the latest progress state from gogdl output."""

    def __init__(self):
        self.percent = 0.0
        self.written = 0
        self.total = 0
        self.speed_mib = 0.0
        self.eta = ""
        # True if gogdl found every file already correct, so it changed nothing
        self.nothing_to_do = False
        # How many files a repair found damaged or missing, if gogdl said
        self.broken_files = None

    def parse_line(self, line):
        """Parse a single line of gogdl output. Returns True if progress was updated."""
        if NOTHING_TO_DO_RE.search(line):
            self.nothing_to_do = True
            return False

        match = BROKEN_FILES_RE.search(line)
        if match:
            self.broken_files = int(match.group("count"))
            return False

        match = PROGRESS_RE.search(line)
        if match:
            self.percent = float(match.group("percent"))
            self.written = int(match.group("written"))
            self.total = int(match.group("total"))
            self.eta = match.group("eta")
            return True

        match = SPEED_RE.search(line)
        if match:
            self.speed_mib = float(match.group("raw_speed"))
            return True

        return False


def run_gogdl(
    command, game_id, path, platform="windows", lang=None, dlcs=None, progress_callback=None, on_started=None
):
    """Run a gogdl command as a subprocess.

    Args:
        command: "download", "update", "repair", or "info"
        game_id: GOG product ID
        path: Installation path
        platform: "windows" or "linux"
        lang: Language code
        dlcs: True (all), False (none), or comma-separated DLC ID string
        progress_callback: Called with (GogdlProgress) on progress updates
        on_started: Called with a function that stops gogdl, once it is running;
            not used for "info"
    Returns:
        For "info": parsed JSON dict
        For other commands: the GogdlProgress, which records the outcome
    Raises:
        FileNotFoundError: if gogdl runtime component is not installed
        RuntimeError: if gogdl fails (with gogdl's error output as the message)
    """
    cmd = _build_command(command, game_id, path, platform, lang, dlcs)

    env = os.environ.copy()
    config_path = os.path.join(settings.CACHE_DIR, "gogdl")
    os.makedirs(config_path, exist_ok=True)
    env["GOGDL_CONFIG_PATH"] = config_path

    logger.info("Running gogdl: %s", " ".join(cmd))

    if command == "info":
        result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
        _read_back_token()
        if result.returncode != 0:
            error_msg = result.stderr.strip() or "gogdl info failed (exit code %d)" % result.returncode
            logger.error("gogdl info failed: %s", error_msg)
            raise RuntimeError(error_msg)
        return json.loads(result.stdout)

    # For download/update/repair, stream stderr for progress
    progress = GogdlProgress()
    error_lines = []
    tracebacks = []

    # gogdl gets a process group of its own, so that stopping it stops any
    # processes it started too.
    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, start_new_session=True
    )

    def stop():
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def read_stderr():
        traceback_lines = []
        for line in process.stderr:
            line = line.rstrip()
            if not line:
                continue
            logger.debug("[gogdl stderr] %s", line)
            if progress.parse_line(line) and progress_callback:
                progress_callback(progress)
            # On a crash the cause is in the traceback before PyInstaller's "[PYI-...:ERROR]"
            # line; its frames are indented, so the first unindented line is the exception.
            # gogdl's own "[name] LEVEL: ..." records can come from its progress thread mid-traceback.
            if line.startswith("Traceback (most recent call last):"):
                traceback_lines = [line]
            elif traceback_lines and not line.startswith("["):
                traceback_lines.append(line)
                if not line[0].isspace():
                    tracebacks.extend(traceback_lines)
                    error_lines.append(line)
                    traceback_lines = []
            elif "ERROR" in line:
                error_lines.append(line)

    def read_stdout():
        for line in process.stdout:
            line = line.rstrip()
            if not line:
                continue
            logger.debug("[gogdl stdout] %s", line)
            if progress.parse_line(line) and progress_callback:
                progress_callback(progress)

    stderr_thread = threading.Thread(target=read_stderr, daemon=True)
    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stderr_thread.start()
    stdout_thread.start()
    if on_started:
        on_started(stop)

    process.wait()
    stderr_thread.join(timeout=5)
    stdout_thread.join(timeout=5)

    _read_back_token()

    if process.returncode != 0:
        if tracebacks:
            logger.error("gogdl crashed:\n%s", "\n".join(tracebacks))
        if error_lines:
            error_msg = "\n".join(error_lines)
        else:
            error_msg = "gogdl %s failed (exit code %d)" % (command, process.returncode)
        logger.error("gogdl %s failed: %s", command, error_msg)
        raise RuntimeError(error_msg)

    return progress


LINUX_MANIFEST_FILENAME = ".gogdl-linux-manifest"


def _find_manifest(game_id, install_dir, runner):
    """Return the on-disk path to the gogdl manifest for this install, or None.

    The Linux native download manager writes `.gogdl-linux-manifest` inside
    the install directory (nested one level under an installDirectory
    subfolder named after the game's display name), while the v2 (Windows)
    manager writes to a shared cache dir keyed by game id alone."""
    if runner == "linux":
        if not install_dir or not os.path.isdir(install_dir):
            return None
        direct = os.path.join(install_dir, LINUX_MANIFEST_FILENAME)
        if os.path.exists(direct):
            return direct
        for entry in os.listdir(install_dir):
            candidate = os.path.join(install_dir, entry, LINUX_MANIFEST_FILENAME)
            if os.path.exists(candidate):
                return candidate
        return None
    win_manifest = os.path.join(settings.CACHE_DIR, "gogdl", "heroic_gogdl", "manifests", str(game_id))
    return win_manifest if os.path.exists(win_manifest) else None


def is_depot_installed(game_id, install_dir, runner):
    """Check if a game was installed via gogdl depot. Both install_dir and
    runner are required: Linux native installs can only be detected from the
    install directory, while Windows installs are tracked by game id."""
    return _find_manifest(game_id, install_dir, runner) is not None


def clear_stale_manifest(game_id, install_dir, runner):
    """Remove any gogdl manifest associated with this install.

    Used before a fresh `download` to ensure gogdl doesn't skip work because
    a previous interrupted install left a manifest behind."""
    manifest = _find_manifest(game_id, install_dir, runner)
    if manifest:
        os.remove(manifest)
        logger.debug("Cleared stale gogdl manifest at %s", manifest)


def get_setup_commands(game_id, game_path, product_ids):
    """Return the (executable, arguments) pairs that finish a Windows depot install.

    gogdl only downloads; GOG leaves registry keys, default user files and the like
    to a setup program. Newer builds share a 'script interpreter', that carries out
    the goggame-*.script files; older ones have an .exe that GOG built for each
    product, among the support files. Both are Inno Setup programs, and need Windows
    paths. They ignore switches they don't know, but can refuse to run without /Language.

    Args:
        game_id: GOG product ID of the base game
        game_path: The directory containing the goggame-*.info files
        product_ids: IDs of the products to set up; the base game, DLCs or both
    """
    manifest_path = _find_manifest(game_id, game_path, "wine")
    if not manifest_path:
        logger.warning("No gogdl manifest for %s, so its setup can't be run", game_id)
        return []
    with open(manifest_path, encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)

    support_path = os.path.join(game_path, "gog-support")
    interpreter = None
    if manifest.get("version") == 1:
        executables = [(c["gameID"], c["executable"]) for c in manifest["product"].get("support_commands") or []]
    else:
        executables = [(p["productId"], p.get("temp_executable")) for p in manifest["products"]]
        if manifest.get("scriptInterpreter"):
            interpreter = _download_script_interpreter()

    commands = []
    for product_id, executable in executables:
        info_path = os.path.join(game_path, "goggame-%s.info" % product_id)
        if product_id not in product_ids or not os.path.isfile(info_path):
            continue
        if interpreter:
            path = interpreter
        elif executable:
            path = os.path.join(support_path, product_id, executable.replace("\\", "/").lstrip("/"))
            if not os.path.isfile(path):
                logger.warning("GOG setup program %s is missing", path)
                continue
        else:
            continue

        with open(info_path, encoding="utf-8") as info_file:
            info = json.load(info_file)
        language = info.get("language") or "English"
        arguments = [
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/DIR=" + _to_windows_path(game_path),
            "/Language=" + language,
            "/LANG=" + language,
            "/ProductId=" + product_id,
            "/galaxyclient",
            "/buildId=%s" % info.get("buildId", ""),
            "/nodesktopshorctut",  # GOG's own typo
            "/nodesktopshortcut",
        ]
        if interpreter:
            arguments.append("/supportDir=" + _to_windows_path(support_path))
        commands.append((path, arguments))
    return commands


def _to_windows_path(path):
    return "Z:" + os.path.abspath(path).replace("/", "\\")


def _download_script_interpreter():
    """Download GOG's script interpreter if it's missing or outdated, and return its path."""
    redist_path = os.path.join(settings.CACHE_DIR, "gogdl", "redist")
    os.makedirs(redist_path, exist_ok=True)
    env = {**os.environ, "GOGDL_CONFIG_PATH": os.path.join(settings.CACHE_DIR, "gogdl")}
    cmd = [_get_gogdl_binary(), "--auth-config-path", GOGDL_AUTH_PATH, "redist", "--ids", "ISI", "--path", redist_path]
    result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
    if result.returncode != 0:
        raise RuntimeError("gogdl redist failed (exit code %d): %s" % (result.returncode, result.stderr.strip()))
    return os.path.join(redist_path, "__redist/ISI/scriptinterpreter.exe")
