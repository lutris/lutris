"""libretro runner"""

import os
from collections.abc import Callable, Iterator
from gettext import gettext as _
from operator import itemgetter
from zipfile import ZipFile

import requests
from gi.repository import GLib

from lutris import settings
from lutris.config import LutrisConfig
from lutris.exceptions import GameConfigError, MissingBiosError, MissingGameExecutableError, UnspecifiedVersionError
from lutris.runners.runner import Runner
from lutris.util import async_choices, cache_single, system
from lutris.util.libretro import RetroConfig
from lutris.util.log import logger
from lutris.util.retroarch.firmware import get_firmware, scan_firmware_directory

RETROARCH_DIR = os.path.join(settings.RUNNER_DIR, "retroarch")
# RetroArch's own folder for the user's settings, saves and BIOS files. Nothing of the user's
# may be kept in the runner directory, which is deleted on updates and uninstalls.
RETROARCH_CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "retroarch")
CONFIG_FILE = "retroarch.cfg"
# Files RetroArch writes next to its config file.
CONFIG_SIDE_FILES = (
    "retroarch-core-options.cfg",
    "content_favorites.lpl",
    "content_history.lpl",
    "content_image_history.lpl",
    "content_music_history.lpl",
    "content_video_history.lpl",
)
DEFAULT_DIRECTORY = "default"
SYSTEM_DIRECTORY_SETTING = "system_directory"
# RetroArch settings for the folders of the user's files, with their folder in RETROARCH_CONFIG_DIR.
USER_DIRECTORY_SETTINGS = {
    SYSTEM_DIRECTORY_SETTING: "system",
    "screenshot_directory": "screenshots",
    "input_remapping_directory": "remaps",
    "playlist_directory": "playlists",
    "thumbnails_directory": "thumbnails",
    "rgui_config_directory": "config",
    "core_assets_directory": "downloads",
    "video_shader_dir": "shaders",
    "overlay_directory": "overlay",
}
# RetroArch settings for the folders that come with a RetroArch build, with their folder in it.
BUILD_DIRECTORY_SETTINGS = {
    "assets_directory": "assets",
    "joypad_autoconfig_dir": "autoconfig",
    "content_database_path": "database/rdb",
    "cheat_database_path": "database/cht",
    "cursor_directory": "database/cursors",
}
# RetroArch settings for the folders Lutris downloads cores to, with their folder in RETROARCH_DIR.
MANAGED_DIRECTORY_SETTINGS = {
    "libretro_directory": "cores",
    "libretro_info_path": "info",
}

RETROARCH_TO_LUTRIS_PLATFORM_MAP = {
    "2048 Game Clone": "",
    "3D Engine": "",
    "3DO": "",
    "3DS": "Nintendo 3DS",
    "Advanced Test Core": "",
    "Amiga": "",
    "Arcade (various)": "Arcade",
    "Atari 2600": "Atari 2600",
    "Atari 5200": "",
    "Atari 7800": "",
    "Atari ST/STE/TT/Falcon": "",
    "BK-0010/BK-0011(M)": "",
    "C128": "",
    "C64": "",
    "C64 SuperCPU": "",
    "Cave Story Game Engine": "",
    "CBM-5x0": "",
    "CBM-II": "",
    "ChaiLove": "",
    "CHIP-8": "",
    "Classic Tomb Raider engine": "",
    "ColecoVision": "",
    "Commodore Amiga": "",
    "CPC": "",
    "CP System I": "",
    "CP System II": "",
    "CP System III": "",
    "Cruzes": "",
    "Dinothawr Game Engine": "",
    "Doom 3 Game Engine": "",
    "Doom 3 XP Game Engine": "",
    "DOOM Game Engine": "",
    "DOS": "",
    "DS": "",
    "FFmpeg": "",
    "Flashback Game Engine": "",
    "FreeChaF": "",
    "Game Boy Advance": "Nintendo Game Boy Advance",
    "Game Boy/Game Boy Color": "Nintendo Game Boy (Color)",
    "Game Boy/Game Boy Color/Game Boy Advance": "Nintendo Game Boy Advance",
    "GameCube / Wii": "Nintendo Wii",
    "Game engine": "",
    "Handheld Electronic": "",
    "Intellivision": "",
    "J2ME": "",
    "Jaguar": "",
    "Java ME": "",
    "LowRes NX": "",
    "Lutro": "",
    "Lynx": "",
    "Magnavox Odyssey2 / Phillips Videopac+": "",
    "Mega Duck": "",
    "Minecraft Game Clone": "",
    "Moonlight": "",
    "MPV": "",
    "Mr.Boom": "",
    "MSX": "Microsoft MSX",
    "MSX/SVI/ColecoVision/SG-1000": "",
    "Multi (various)": "",
    "Music": "",
    "Neo Geo": "",
    "Neo Geo Pocket (Color)": "SNK Neo Geo Pocket (Color)",
    "Nintendo 64": "Nintendo 64",
    "Nintendo DS": "Nintendo DS",
    "Nintendo Entertainment System": "Nintendo NES",
    "Oberon RISC machine": "",
    "Outrun Game Engine": "",
    "Palm OS": "",
    "PC": "",
    "PC-8000 / PC-8800 series": "",
    "PC-98": "",
    "PC Engine/PCE-CD": "",
    "PC Engine SuperGrafx": "",
    "PC Engine/SuperGrafx/CD": "",
    "PC-FX": "",
    "PET": "",
    "Physics Toy": "",
    "PICO8": "",
    "PlayStation": "Sony PlayStation",
    "PLUS/4": "",
    "Pokemon Mini": "",
    "Pong Game Clone": "",
    "PSP": "Sony Playstation Portable",
    "Quake 3 Game Engine": "",
    "Quake Game Engine": "",
    "Quake II Game Engine": "",
    "Redbook": "",
    "Rick Dangerous Game Engine": "",
    "RPG Maker 2000/2003 Game Engine": "",
    "SAM coupe": "",
    "Saturn": "Sega Saturn",
    "Sega 8/16-bit + 32X (Various)": "",
    "Sega 8/16-bit (Various)": "",
    "Sega 8-bit": "",
    "Sega 8-bit (MS/GG/SG-1000)": "",
    "Sega Dreamcast": "Sega Dreamcast",
    "Sega Genesis": "Sega Genesis/Mega Drive",
    "Sega Master System": "Sega Master System",
    "SEGA Visual Memory Unit": "",
    "Sharp X1": "",
    "Sharp X68000": "",
    "SNK Neo Geo CD": "",
    "Sony PlayStation 2": "",
    "Super Nintendo Entertainment System": "Nintendo SNES",
    "Super Nintendo Entertainment System / Game Boy / Game Boy Color": "",
    "Supervision": "",
    "Test for netplay": "",
    "Thomson MO/TO": "",
    "TIC-80": "",
    "Tyrian Game Engine": "",
    "Uzebox": "",
    "Vectrex": "",
    "VIC-20": "",
    "Virtual Boy": "Nintendo Virtual Boy",
    "Wolfenstein 3D Game Engine": "",
    "WonderSwan/Color": "Bandai WonderSwan Color",
    "Xbox": "",
    "ZX81": "",
    "ZX Spectrum (various)": "",
}


def get_default_config_path(path):
    """Return the path of a folder Lutris manages in the runner directory, like the cores."""
    return os.path.join(RETROARCH_DIR, path)


def get_user_path(path):
    """Return the path of one of the user's files or folders, in RetroArch's own config folder."""
    return os.path.join(RETROARCH_CONFIG_DIR, path)


def _download_libretro_info():
    """Download the libretro core info archive from the buildbot. Run on a worker thread."""
    info_path = os.path.join(RETROARCH_DIR, "info")
    req = requests.get("http://buildbot.libretro.com/assets/frontend/info.zip", allow_redirects=True, timeout=5)
    if req.status_code == requests.codes.ok:  # pylint: disable=no-member
        os.makedirs(RETROARCH_DIR, exist_ok=True)
        with open(os.path.join(RETROARCH_DIR, "info.zip"), "wb") as info_zip:
            info_zip.write(req.content)
        with ZipFile(os.path.join(RETROARCH_DIR, "info.zip"), "r") as info_zip:
            info_zip.extractall(info_path)
        return True
    logger.error("Error retrieving libretro info archive from server: %s - %s", req.status_code, req.reason)
    return False


def _get_configured_directory(config_file: str, key: str) -> str | None:
    """Return a directory set in a RetroArch config file, or None if it is not set there."""
    if not system.path_exists(config_file):
        return None
    directory = RetroConfig(config_file).get(key)
    if not directory or directory == "default":
        return None
    # RetroArch expands a leading ':' to the directory containing the config file.
    if directory.startswith(":"):
        directory = os.path.join(os.path.dirname(config_file), directory[1:].lstrip("/\\"))
    return os.path.expanduser(directory)


def _get_config_file(config: LutrisConfig | None) -> str:
    config_file = config.runner_config.get("config_file") if config else None
    return config_file or get_user_path(CONFIG_FILE)


def _get_custom_info_directory(config_file: str) -> str | None:
    """Return the directory where a custom RetroArch has its core info files, or None if
    it uses those that Lutris downloads."""
    # Without a setting for it, RetroArch looks for them next to the cores
    info_path = _get_configured_directory(config_file, "libretro_info_path") or _get_configured_directory(
        config_file, "libretro_directory"
    )
    if not info_path or not os.path.isdir(info_path):
        return None
    if os.path.realpath(info_path) == os.path.realpath(get_default_config_path("info")):
        return None
    return info_path


def _read_libretro_cores(info_path: str) -> list[tuple[str, str, str]]:
    """Return (label, identifier, system) for the emulators among the info files in a directory."""
    cores = []
    for info_file in os.listdir(info_path):
        if "_libretro.info" not in info_file:
            continue
        core_identifier = info_file.replace("_libretro.info", "")
        core_config = RetroConfig(os.path.join(info_path, info_file))
        if "categories" in core_config.keys() and "Emulator" in core_config["categories"]:
            core_label = core_config["display_name"] or ""
            core_system = core_config["systemname"] or ""
            cores.append((core_label, core_identifier, core_system))
    cores.sort(key=itemgetter(0))
    return cores


@cache_single
def get_libretro_cores():
    """Return the list of cores that Lutris can install, by reading the info files it downloaded.

    If the info archive hasn't been downloaded yet, performs a synchronous download. Callers on
    the UI thread should prefer triggering the async download via get_core_choices() first, so
    this fallback is rarely reached in practice.
    """
    info_path = os.path.join(RETROARCH_DIR, "info")
    if not os.path.exists(info_path):
        if not _download_libretro_info():
            return []
    return _read_libretro_cores(info_path)


def _get_custom_cores(config_file: str) -> list[tuple[str, str, str]]:
    """Return the cores that a custom RetroArch knows about. This is not cached, since other
    programs can add cores there at any time."""
    try:
        info_path = _get_custom_info_directory(config_file)
        return _read_libretro_cores(info_path) if info_path else []
    except OSError as ex:
        # We have no control over these files, and can do without them
        logger.warning("Can't read the core info of the RetroArch configured in %s: %s", config_file, ex)
        return []


def _iter_cores(config_file: str) -> Iterator[tuple[str, str, str]]:
    """Yield the cores of a custom RetroArch, then those Lutris can install; a core can be in
    both. This is a generator so that a core found in the former needs no download."""
    yield from _get_custom_cores(config_file)
    yield from get_libretro_cores()


def _get_pending_core_choices(_option_key: str = "core", config: LutrisConfig | None = None) -> list[tuple[str, str]]:
    """The choices that are available while the info archive is still being downloaded."""
    return [(core[0], core[1]) for core in _get_custom_cores(_get_config_file(config))]


@async_choices(
    generate=_download_libretro_info,
    ready=lambda: os.path.exists(os.path.join(RETROARCH_DIR, "info")),
    invalidate=get_libretro_cores.cache_clear,
    error_message="Failed to download libretro info archive",
    get_pending=_get_pending_core_choices,
)
def get_core_choices(_option_key: str = "core", config: LutrisConfig | None = None) -> list[tuple[str, str]]:
    """Return (label, identifier) pairs for all known libretro cores, for use as a choices callable.

    This includes the cores of a custom RetroArch, if the config has a config file for one.

    If RetroArch is installed but the info archive hasn't been downloaded yet, kicks off a
    background download and returns only those of the custom RetroArch. Any callbacks registered via
    register_reload_callback() are invoked on the UI thread when the download completes, so
    dropdowns can repopulate without the user having to close and reopen the dialog.
    """
    labels: dict[str, str] = {}
    for label, identifier, _system in _iter_cores(_get_config_file(config)):
        labels.setdefault(identifier, label)
    return sorted(((label, identifier) for identifier, label in labels.items()), key=itemgetter(0))


class libretro(Runner):
    human_name = _("Libretro")
    description = _("Multi-system emulator")
    runnable_alone = True
    runner_executable = "retroarch/retroarch"
    flatpak_id = "org.libretro.RetroArch"
    # Only get_platform() needs the platforms, and it reads them from the core info itself.
    platform_dict = NotImplemented

    game_options = [
        {"option": "main_file", "type": "file", "label": _("ROM file")},
        {
            "option": "core",
            "type": "choice",
            "label": _("Core"),
            "choices": get_core_choices,
        },
    ]

    runner_options = [
        {
            "option": "config_file",
            "type": "file",
            "label": _("Config file"),
            "default": os.path.join(RETROARCH_DIR, "retroarch.cfg"),
        },
        {
            "option": "fullscreen",
            "type": "bool",
            "label": _("Fullscreen"),
            "default": True,
        },
        {
            "option": "verbose",
            "type": "bool",
            "label": _("Verbose logging"),
            "default": False,
        },
    ]

    @property
    def directory(self):
        return os.path.join(settings.RUNNER_DIR, "retroarch")

    def get_platform(self):
        game_core = self.game_config.get("core")
        if not game_core:
            logger.warning("Game don't have a core set")
            return
        for core in _iter_cores(self.get_config_file()):
            if core[1] == game_core:
                return RETROARCH_TO_LUTRIS_PLATFORM_MAP.get(core[2]) or core[2]
        logger.warning("'%s' not found in Libretro cores", game_core)
        return ""

    def get_cores_directory(self):
        """Return the directory RetroArch loads cores from.

        Honors the 'libretro_directory' setting in the effective RetroArch config file, so a
        custom RetroArch executable/config that keeps its cores elsewhere (e.g.
        ~/.config/retroarch/cores) works. Falls back to Lutris's own managed cores folder when the
        config file is missing or doesn't specify a directory.
        """
        return _get_configured_directory(self.get_config_file(), "libretro_directory") or get_default_config_path(
            "cores"
        )

    def get_core_path(self, core):
        """Prefer the configured core, falling back to the copy installed by Lutris."""
        core_filename = "{}_libretro.so".format(core)
        configured = os.path.join(self.get_cores_directory(), core_filename)
        managed = os.path.join(get_default_config_path("cores"), core_filename)
        if not os.path.isfile(configured) and os.path.isfile(managed):
            return managed
        return configured

    def get_core_info_path(self, core: str) -> str:
        """Prefer the info file of a custom RetroArch, falling back to the one Lutris downloaded."""
        info_filename = "{}_libretro.info".format(core)
        custom_directory = _get_custom_info_directory(self.get_config_file())
        if custom_directory:
            custom = os.path.join(custom_directory, info_filename)
            if os.path.isfile(custom):
                return custom
        return os.path.join(get_default_config_path("info"), info_filename)

    def get_version(self, use_default=True):
        return self.game_config["core"]

    def check_installed(self, core=None, **kwargs) -> bool:
        core = core or kwargs.get("version")
        if not core and self.has_explicit_config and self.game_config.get("core"):
            core = self.game_config["core"]
        if not core or self.runner_config.get("runner_executable"):
            return super().check_installed(**kwargs)
        is_core_installed = system.path_exists(self.get_core_path(core))
        return super().check_installed(**kwargs) and is_core_installed

    def is_installed_for(self, interpreter):
        core = interpreter.installer.script["game"].get("core")
        return self.is_installed(core=core, suppress_allowed=False)

    def get_installer_runner_version(self, installer, use_runner_config: bool = True) -> str:
        version = installer.script["game"].get("core")
        if not version:
            raise UnspecifiedVersionError(_("The installer does not specify the libretro 'core' version."))
        return version

    def supports_version_install(self):
        """Libretro does NOT really support installing a specific version, however
        it abuses the version parameter to install/uninstall its core plugins
        """
        return True

    def install(self, install_ui_delegate, version=None, callback=None):
        captured_super = super()  # super() does not work inside install_core()

        def on_installed():
            get_libretro_cores.cache_clear()
            if callback:
                callback()

        def install_core():
            if not version:
                on_installed()
            else:
                captured_super.install(install_ui_delegate, version, on_installed)

        if not super().is_installed(suppress_allowed=False):
            captured_super.install(install_ui_delegate, version=None, callback=install_core)
        else:
            captured_super.install(install_ui_delegate, version, on_installed)

    def uninstall(self, uninstall_callback: Callable[[], None] | None = None, version: str | None = None) -> None:
        if not version:
            return super().uninstall(uninstall_callback)

        core_so_path = os.path.join(get_default_config_path("cores"), "{}_libretro.so".format(version))
        if os.path.isfile(core_so_path):
            system.remove_folder(core_so_path, uninstall_callback)

    def get_run_data(self):
        return {
            "command": self.get_command() + self.get_runner_parameters(),
            "env": self.get_env(),
        }

    def get_config_file(self):
        return _get_config_file(self.config)

    def get_legacy_user_files(self) -> dict[str, str]:
        names = (CONFIG_FILE, *CONFIG_SIDE_FILES, *USER_DIRECTORY_SETTINGS.values())
        return {name: get_user_path(name) for name in names}

    def set_config_directories(self, retro_config, is_new_config):
        """Keep the folders of the user's files out of the runner directory, and point
        RetroArch to the folders of the build in use. Settings pointing anywhere else are
        the user's own and are left alone; missing ones are only set in a new config."""
        directories = {setting: get_user_path(folder) for setting, folder in USER_DIRECTORY_SETTINGS.items()}
        build_dir = self.get_build_dir()
        if build_dir:
            for setting, folder in BUILD_DIRECTORY_SETTINGS.items():
                directories[setting] = os.path.join(build_dir, folder)
            for setting, folder in MANAGED_DIRECTORY_SETTINGS.items():
                directories[setting] = get_default_config_path(folder)
        changed = False
        for setting, directory in directories.items():
            current = retro_config[setting]
            if current == directory:
                continue
            if is_new_config or system.path_contains(RETROARCH_DIR, current):
                logger.info("Setting RetroArch's %s to %s (was %s)", setting, directory, current)
                retro_config[setting] = directory
                changed = True
        if changed:
            retro_config.save()

    @staticmethod
    def get_system_directory(retro_config):
        """Return the system directory used for storing BIOS and firmwares."""
        system_directory = retro_config[SYSTEM_DIRECTORY_SETTING]
        if not system_directory or system_directory == DEFAULT_DIRECTORY:
            system_directory = get_user_path(USER_DIRECTORY_SETTINGS[SYSTEM_DIRECTORY_SETTING])
        return os.path.expanduser(system_directory)

    def prelaunch(self):
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        self.migrate_legacy_user_files()
        config_file = self.get_config_file()
        is_new_config = not system.path_exists(config_file)
        if is_new_config:
            os.makedirs(os.path.dirname(config_file), exist_ok=True)
            with open(config_file, "w", encoding="utf-8") as f:
                f.write("# Lutris RetroArch Configuration")
        retro_config = RetroConfig(config_file)
        self.set_config_directories(retro_config, is_new_config)

        core = self.game_config.get("core")
        info_file = self.get_core_info_path(core)
        if system.path_exists(info_file):
            core_info = RetroConfig(info_file)
            try:
                firmware_count = int(core_info["firmware_count"])
                mandatory_firmware_count = sum(
                    1 for i in range(firmware_count) if not core_info.get("firmware%d_opt" % i)
                )
            except (ValueError, TypeError):
                firmware_count = 0
                mandatory_firmware_count = 0
            system_path = self.get_system_directory(retro_config)
            notes = str(core_info["notes"] or "")
            checksums = {}
            if notes.startswith("(!)"):
                parts = notes.split("|")
                for part in parts:
                    try:
                        filename, checksum = part.split(" (md5): ")
                    except ValueError:
                        logger.warning("Unable to parse firmware info: %s", notes)
                        continue
                    filename = filename.replace("(!) ", "")
                    checksums[filename] = checksum

            # If this requires firmware, confirm we have the firmware folder configured in the first place
            # then rescan it in case the user added anything since the last time they changed it
            if mandatory_firmware_count > 0:
                lutris_config = LutrisConfig()
                firmware_directory = lutris_config.raw_system_config.get("bios_path")
                if not firmware_directory:
                    raise MissingBiosError(
                        _("The emulator files BIOS location must be configured in the Preferences dialog.")
                    )
                scan_firmware_directory(firmware_directory)

            for index in range(firmware_count):
                optional_prefix = "Optional firmware" if core_info.get("firmware%d_opt" % index) else "Firmware"
                firmware_filename = core_info["firmware%d_path" % index]
                firmware_path = os.path.join(system_path, firmware_filename)
                firmware_name = firmware_filename.split("/")[-1]
                firmware_checksum = checksums.get(firmware_name)
                if system.path_exists(firmware_path):
                    if firmware_checksum:
                        checksum = system.get_md5_hash(firmware_path)
                        if checksum == firmware_checksum:
                            checksum_status = "Checksum good"
                        else:
                            checksum_status = "Checksum failed"
                    else:
                        checksum_status = "No checksum info"
                    logger.info("%s '%s' found (%s)", optional_prefix, firmware_filename, checksum_status)
                else:
                    logger.warning("%s '%s' not found!", optional_prefix, firmware_filename)
                    if firmware_checksum:
                        get_firmware(firmware_name, firmware_checksum, system_path)

    def get_runner_parameters(self):
        parameters = []

        # Fullscreen
        fullscreen = self.runner_config.get("fullscreen")
        if fullscreen:
            parameters.append("--fullscreen")

        # Verbose
        verbose = self.runner_config.get("verbose")
        if verbose:
            parameters.append("--verbose")

        parameters.append("--config={}".format(self.get_config_file()))
        return parameters

    def play(self):
        command = self.get_command() + self.get_runner_parameters()

        # Core
        core = self.game_config.get("core")
        if not core:
            raise GameConfigError(_("No core has been selected for this game"))
        command.append("--libretro={}".format(self.get_core_path(core)))

        # Main file
        file = self.game_config.get("main_file")
        if not file:
            raise GameConfigError(_("No game file specified"))
        if not system.path_exists(file):
            raise MissingGameExecutableError(filename=file)
        command.append(file)
        return {"command": command}
