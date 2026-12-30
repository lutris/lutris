"""Linux specific platform code"""

import json
import os
import platform
import re
import resource
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from gettext import gettext as _
from typing import Any, cast

from lutris import settings
from lutris.exceptions import MisconfigurationError
from lutris.util import cache_single, flatpak, system
from lutris.util.graphics import drivers, glxinfo, vkquery
from lutris.util.graphics.glxinfo import GlxInfo
from lutris.util.log import logger

try:
    import distro
except ImportError:
    logger.warning("Package 'distro' unavailable. Unable to read Linux distribution")
    distro = None

# Linux components used by lutris
SYSTEM_COMPONENTS = {
    "COMMANDS": [
        "xrandr",
        "fuser",
        "glxinfo",
        "vulkaninfo",
        "7z",
        "gtk-update-icon-cache",
        "lspci",
        "ldconfig",
    ],
    "OPTIONAL_COMMANDS": [
        "fluidsynth",
        "nvidia-smi",
    ],
    "TERMINALS": [
        "xterm",
        "gnome-terminal",
        "konsole",
        "xfce4-terminal",
        "pantheon-terminal",
        "terminator",
        "mate-terminal",
        "urxvt",
        "cool-retro-term",
        "Eterm",
        "guake",
        "lilyterm",
        "lxterminal",
        "roxterm",
        "rxvt",
        "aterm",
        "sakura",
        "st",
        "terminology",
        "termite",
        "tilix",
        "wterm",
        "kitty",
        "yuakuake",
        "qterminal",
        "alacritty",
        "kgx",
        "deepin-terminal",
        "wezterm",
        "foot",
        "ptyxis",
    ],
    "LIBRARIES": {
        "OPENGL": ["libGL.so.1"],
        "VULKAN": ["libvulkan.so.1"],
        "WINE": ["libsqlite3.so.0"],
        "RADEON": ["libvulkan_radeon.so"],
        "GAMEMODE": ["libgamemodeauto.so"],
        "GNUTLS": ["libgnutls.so.30"],
    },
}


@cache_single
def is_exherbo_with_cross_i686() -> bool:
    return system.path_exists("/etc/exherbo-release") and system.path_exists("/etc/ld-i686-pc-linux-gnu.cache")


def get_32_bit_x86_library_arch() -> str:
    """Return the architecture name that 32-bit x86 libraries are filed under: 'libc6' on
    Exherbo with the i686 cross toolchain, whose ldconfig flags them that way, else 'i386'."""
    return "libc6" if is_exherbo_with_cross_i686() else "i386"


class LinuxSystem:  # pylint: disable=too-many-public-methods
    """Global cache for system commands"""

    _cache = {}

    multiarch_lib_folders = [
        ("/lib", "/lib64"),
        ("/lib32", "/lib64"),
        ("/usr/lib", "/usr/lib64"),
        ("/usr/lib32", "/usr/lib64"),
        ("/lib/i386-linux-gnu", "/lib/x86_64-linux-gnu"),
        ("/usr/lib/i386-linux-gnu", "/usr/lib/x86_64-linux-gnu"),
        ("/usr/lib", "/opt/32/lib"),
        ("/usr/i686-pc-linux-gnu/lib", "/usr/x86_64-pc-linux-gnu/lib"),
    ]

    soundfont_folders = [
        "/usr/share/sounds/sf2",
        "/usr/share/soundfonts",
    ]

    recommended_no_file_open = 524288
    required_components = ["OPENGL", "VULKAN", "GNUTLS"]
    optional_components = ["WINE", "GAMEMODE"]

    # Defaults for the lazy caches read by the properties below. `_glxinfo_unset`
    # is the "not loaded yet" marker, so a cached `None` can mean "no glxinfo".
    # They are class attributes so the properties also work on instances built
    # with __new__() instead of __init__(), which is what the tests do.
    _glxinfo_unset: object = object()
    _glxinfo: object = _glxinfo_unset
    _shared_libraries: dict[str, list["SharedLibrary"]] | None = None

    def __init__(self) -> None:
        for key in ("COMMANDS", "OPTIONAL_COMMANDS", "TERMINALS"):
            self._cache[key] = {}
            for command in SYSTEM_COMPONENTS[key]:
                command_path = shutil.which(command)
                if not command_path:
                    command_path = self.get_sbin_path(command)
                if command_path:
                    self._cache[key][command] = command_path
                elif key == "COMMANDS":
                    logger.warning("Command '%s' not found on your system", command)

        # Detect if system is 64bit capable
        self.is_64_bit = sys.maxsize > 2**32
        self.arch = self.get_arch()
        self.populate_sound_fonts()
        self.soft_limit, self.hard_limit = self.get_file_limits()

    @property
    def shared_libraries(self) -> dict[str, list["SharedLibrary"]]:
        if self._shared_libraries is None:
            # Assign the result before populating: populate_libraries() reads the
            # cache back through this property, so this avoids infinite recursion.
            self._shared_libraries = self.get_shared_libraries()
            self.populate_libraries()
        return self._shared_libraries

    @property
    def glxinfo(self) -> GlxInfo | None:
        match self._glxinfo:
            case GlxInfo() as glx:
                return glx
            case None:
                return None
            case _:
                result = self._glxinfo = self.get_glxinfo()
                return result

    @staticmethod
    def get_sbin_path(command: str) -> str | None:
        """Some distributions don't put sbin directories in $PATH"""
        path_candidates = ["/sbin", "/usr/sbin"]
        for candidate in path_candidates:
            command_path = os.path.join(candidate, command)
            if os.path.exists(command_path):
                return command_path
        return None

    @staticmethod
    def get_file_limits() -> tuple[int, int]:
        return resource.getrlimit(resource.RLIMIT_NOFILE)

    def has_enough_file_descriptors(self) -> bool:
        return self.hard_limit >= self.recommended_no_file_open

    @staticmethod
    def get_cpus() -> list[dict[str, str]]:
        """Parse the output of /proc/cpuinfo"""
        cpus = [{}]
        cpu_index = 0
        with open("/proc/cpuinfo", encoding="utf-8") as cpuinfo:
            for line in cpuinfo.readlines():
                if not line.strip():
                    cpu_index += 1
                    cpus.append({})
                    continue
                key, value = line.split(":", 1)
                cpus[cpu_index][key.strip()] = value.strip()
        return [cpu for cpu in cpus if cpu]

    @staticmethod
    def get_drives() -> list[dict[str, Any]]:
        """Return a list of drives with their filesystems"""
        findmnt_output = system.read_process_output(["findmnt", "-J", "--list"])
        if not findmnt_output:
            return []
        try:
            filesystems = json.loads(findmnt_output).get("filesystems", [])
        except json.JSONDecodeError as ex:
            logger.exception("Unable to parse findmnt output: %s", ex)
            return []
        return [drive for drive in filesystems if drive.get("fstype") not in (None, "squashfs")]

    @staticmethod
    def _iter_filesystems(devices: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        """Yield filesystems and nested filesystems from findmnt output."""
        devices = list(devices)
        while devices:
            device = devices.pop()
            devices.extend(device.get("children", []))
            yield device

    @staticmethod
    def _path_is_on_mount(path: str, mount_point: str) -> bool:
        try:
            return os.path.commonpath((path, mount_point)) == mount_point
        except ValueError:
            # Paths on different drives can raise ValueError.
            return False

    @staticmethod
    def get_ram_info() -> dict[str, str]:
        """Parse the output of /proc/meminfo and return RAM information in kB"""
        mem = {}
        with open("/proc/meminfo", encoding="utf-8") as meminfo:
            for line in meminfo.readlines():
                key, value = line.split(":", 1)
                mem[key.strip()] = value.strip("kB \n")
        return mem

    def get_dist_info(self) -> str | tuple[str, str, str]:
        """Return distribution information"""
        if distro is None:
            return "unknown"
        # In Flatpak, read host's os-release instead of the runtime's
        if self.is_flatpak():
            host_distro = distro.LinuxDistribution(root_dir="/run/host")
            return host_distro.name(), host_distro.version(), host_distro.codename()
        return distro.name(), distro.version(), distro.codename()

    @staticmethod
    def get_arch() -> str | None:
        """Return the system architecture only if compatible
        with the supported architectures from the Lutris API
        """
        match platform.machine():
            case "x86_64":
                return "x86_64"
            case "i386" | "i686":
                return "i386"
            case m if "armv7" in m:
                return "armv7"
            case "aarch64" | "arm64":
                return "aarch64"
            case m:
                logger.warning("Unsupported architecture %s", m)
                return None

    @staticmethod
    def get_kernel_version() -> str:
        """Get kernel info from /proc/version"""
        with open("/proc/version", encoding="utf-8") as kernel_info:
            info = kernel_info.readlines()[0]
            version = info.split(" ")[2]
        return version

    def gamemode_available(self) -> bool:
        """Return whether gamemode is available"""
        return system.can_find_executable("gamemoderun")

    def nvidia_gamescope_support(self) -> bool:
        """Return whether gamescope is supported if we're on nvidia"""
        if not drivers.is_nvidia():
            return True

        # 515.43.04 was the first driver to support
        # VK_EXT_image_drm_format_modifier, required by gamescope.
        try:
            minimum_nvidia_version_supported = 515
            driver_info = drivers.get_nvidia_driver_info()
            driver_version = driver_info["version"]
            if not driver_version:
                return False
            major_version = int(driver_version.split(".")[0])
            return major_version >= minimum_nvidia_version_supported
        except Exception as ex:
            logger.exception("Unable to determine NVidia version: %s", ex)
            return False

    def has_steam(self) -> bool:
        """Return whether Steam is installed locally"""
        return (
            system.can_find_executable("steam")
            or flatpak.is_app_installed("com.valvesoftware.Steam")
            or os.path.exists(os.path.expanduser("~/.steam/steam/ubuntu12_32/steam"))
        )

    @property
    def display_server(self) -> str:
        """Return the display server used"""
        return os.environ.get("XDG_SESSION_TYPE", "unknown")

    def is_flatpak(self) -> bool:
        """Check is we are running inside Flatpak sandbox"""
        return system.path_exists("/.flatpak-info")

    @property
    def runtime_architectures(self) -> list[str]:
        """Return the architectures supported on this machine"""
        x86 = get_32_bit_x86_library_arch()
        if self.arch == "x86_64":
            return [x86, "x86_64"]
        return [x86]

    @property
    def requirements(self) -> list[str]:
        return self.get_requirements()

    @property
    def critical_requirements(self) -> list[str]:
        return self.get_requirements(include_optional=False)

    def get_fs_type_for_path(self, path: str) -> str | None:
        """Return the filesystem type a given path uses"""
        path = os.path.realpath(os.path.expanduser(path))
        matching_device = None
        matching_mount_point = ""

        for device in self._iter_filesystems(self.get_drives()):
            target = device.get("target")
            if not target or not device.get("fstype"):
                continue

            mount_point = os.path.realpath(os.path.expanduser(target))
            if self._path_is_on_mount(path, mount_point) and len(mount_point) > len(matching_mount_point):
                matching_device = device
                matching_mount_point = mount_point

        if not matching_device:
            return None

        fs_type = matching_device["fstype"]
        if fs_type == "fuseblk":
            out = system.read_process_output(["blkid", "-o", "value", "-s", "TYPE", matching_device["source"]])
            fs_type = out.strip() if out else fs_type

        return cast(str, fs_type)

    def get_glxinfo(self) -> GlxInfo | None:
        """Return a GlxInfo instance if the gfxinfo tool is available"""
        if not self.get("glxinfo"):
            return None
        _glxinfo = glxinfo.GlxInfo()
        if not hasattr(_glxinfo, "display"):
            logger.warning("Invalid glxinfo received")
            return None
        return _glxinfo

    def get_requirements(self, include_optional: bool = True) -> list[str]:
        """Return used system requirements"""
        _requirements = self.required_components.copy()
        if include_optional:
            _requirements += self.optional_components
            if drivers.is_amd():
                _requirements.append("RADEON")
        return _requirements

    def get(self, command: str) -> str | None:
        """Return a system command path if available"""
        return self._cache["COMMANDS"].get(command)

    def get_terminals(self) -> list[str]:
        """Return list of installed terminals"""
        return list(self._cache["TERMINALS"].values())

    def get_soundfonts(self) -> list[str]:
        """Return path of available soundfonts"""
        return cast(list[str], self._cache["SOUNDFONTS"])

    def get_lib_folders(self) -> list[str]:
        """Return shared library folders, sorted by most used to least used"""
        lib_folder_counter = Counter(lib.dirname for lib_list in self.shared_libraries.values() for lib in lib_list)
        return [path[0] for path in lib_folder_counter.most_common()]

    def iter_lib_folders(self) -> Iterator[str]:
        """Loop over existing 32/64 bit library folders"""
        exported_lib_folders = set()
        for lib_folder in self.get_lib_folders():
            exported_lib_folders.add(lib_folder)
            yield lib_folder
        for lib_paths in self.multiarch_lib_folders:
            if self.arch != "x86_64":
                # On non amd64 setups, only the first element is relevant
                lib_paths = [lib_paths[0]]
            else:
                # Ignore paths where 64-bit path is link to supposed 32-bit path
                if os.path.realpath(lib_paths[0]) == os.path.realpath(lib_paths[1]):
                    continue
            if all(os.path.exists(path) for path in lib_paths):
                if lib_paths[0] not in exported_lib_folders:
                    yield lib_paths[0]
                if len(lib_paths) != 1:
                    if lib_paths[1] not in exported_lib_folders:
                        yield lib_paths[1]

    def get_ldconfig_libs(self) -> list[str]:
        """Return a list of available libraries, as returned by `ldconfig -p`."""
        ldconfig = self.get("ldconfig")
        if not ldconfig:
            logger.error("Could not detect ldconfig on this system")
            return []

        ld_cmd = [ldconfig, "-p"]
        if is_exherbo_with_cross_i686():
            ld_cmd = [ldconfig, "-C", "/etc/ld-i686-pc-linux-gnu.cache", "-p"]

        output = system.read_process_output(ld_cmd)
        if not output:
            logger.warning("ldconfig did not return any output")
            return []
        return [line.strip("\t") for line in output.split("\n") if line.startswith("\t")]

    def get_shared_libraries(self) -> dict[str, list["SharedLibrary"]]:
        """Loads all available libraries on the system as SharedLibrary instances
        The libraries are stored in a defaultdict keyed by library name.
        """
        shared_libraries = defaultdict(list)
        for lib_line in self.get_ldconfig_libs():
            try:
                lib = SharedLibrary.new_from_ldconfig(lib_line)
            except ValueError:
                logger.error("Invalid ldconfig line: %s", lib_line)
                continue
            if lib.arch not in self.runtime_architectures:
                continue
            shared_libraries[lib.name].append(lib)
        return shared_libraries

    def populate_libraries(self) -> None:
        """Populates the LIBRARIES cache with what is found on the system"""
        self._cache["LIBRARIES"] = {}
        for arch in self.runtime_architectures:
            self._cache["LIBRARIES"][arch] = defaultdict(list)
        for req in self.requirements:
            for lib in SYSTEM_COMPONENTS["LIBRARIES"][req]:  # type: ignore
                for shared_lib in self.shared_libraries[lib]:
                    self._cache["LIBRARIES"][shared_lib.arch][req].append(lib)

    def populate_sound_fonts(self) -> None:
        """Populates the soundfont cache"""
        soundfonts: list[str] = []
        for folder in self.soundfont_folders:
            try:
                soundfonts.extend(os.listdir(folder))
            except OSError as ex:
                logger.debug("Could not read soundfont folder %s: %s", folder, ex)
        self._cache["SOUNDFONTS"] = soundfonts

    def get_missing_requirement_libs(self, req: str) -> list[list[str]]:
        """Return, for each supported architecture, the libraries required by `req`
        that are missing from the system.
        """
        _ = self.shared_libraries  # ensure LIBRARIES cache is populated
        libraries = self._cache["LIBRARIES"]
        required_libs = set(SYSTEM_COMPONENTS["LIBRARIES"][req])  # type: ignore
        return [list(required_libs - set(libraries[arch][req])) for arch in self.runtime_architectures]

    def get_missing_libs(self) -> dict[str, list[list[str]]]:
        """Return a dictionary of missing libraries"""
        return {req: self.get_missing_requirement_libs(req) for req in self.requirements}

    def get_missing_lib_arch(self, requirement: str) -> list[str]:
        """Return the architectures that are missing at least one library required
        by `requirement`.
        """
        missing_by_arch = self.get_missing_requirement_libs(requirement)
        return [arch for arch, missing in zip(self.runtime_architectures, missing_by_arch) if missing]

    def is_feature_supported(self, feature: str) -> bool:
        """Return whether the system has the necessary libs to support a feature"""
        if feature == "ACO":
            try:
                mesa_version = cast(str, LINUX_SYSTEM.glxinfo.GLX_MESA_query_renderer.version)  # type: ignore
                return mesa_version >= "19.3"
            except (AttributeError, TypeError) as ex:
                logger.debug("Unable to determine Mesa version for ACO support: %s", ex)
                return False
        return not self.get_missing_requirement_libs(feature)[0]

    def is_vulkan_supported(self) -> bool:
        """Return whether the native Vulkan loader works and finds a device. A missing
        32-bit loader does not count against this, as 64-bit games and WoW64 Wine builds
        don't need it; see is_32_bit_vulkan_missing()."""
        return vkquery.is_vulkan_supported()

    def is_32_bit_vulkan_missing(self) -> bool:
        """Return whether this is a 64-bit system that lacks the 32-bit Vulkan loader;
        32-bit games will then likely fail to start with DXVK or VKD3D."""
        return self.arch == "x86_64" and get_32_bit_x86_library_arch() in self.get_missing_lib_arch("VULKAN")


class SharedLibrary:
    """Representation of a Linux shared library"""

    default_arch = "i386"

    def __init__(self, name: str, flags: str, path: str):
        self.name = name
        self.flags = [flag.strip() for flag in flags.split(",")]
        self.path = path

    @classmethod
    def new_from_ldconfig(cls, ldconfig_line: str) -> "SharedLibrary":
        """Create a SharedLibrary instance from an output line from ldconfig"""
        lib_match = re.match(r"^(.*) \((.*)\) => (.*)$", ldconfig_line)
        if not lib_match:
            raise ValueError("Received incorrect value for ldconfig line: %s" % ldconfig_line)
        return cls(lib_match.group(1), lib_match.group(2), lib_match.group(3))

    @property
    def arch(self) -> str:
        """Return the architecture for a shared library"""
        detected_arch = ["x86-64", "x32"]

        if is_exherbo_with_cross_i686():
            detected_arch.append("libc6")

        for arch in detected_arch:
            if arch in self.flags:
                return arch.replace("-", "_")
        return self.default_arch

    @property
    def basename(self) -> str:
        """Return the name of the library without an extention"""
        return self.name.split(".so")[0]

    @property
    def dirname(self) -> str:
        """Return the directory where the lib resides"""
        return os.path.dirname(self.path)

    def __str__(self) -> str:
        return "%s (%s)" % (self.name, self.arch)


LINUX_SYSTEM = LinuxSystem()


def get_default_runner_wine_version() -> str:
    """Return the Wine version configured in the Wine runner configuration,
    falling back to the global default if none is set."""
    try:
        from lutris.runners.wine import wine

        return wine().read_version_from_config()
    except Exception as ex:
        logger.exception("Unable to determine the default Wine version: %s", ex)
        return "Unknown"


def gather_system_info() -> dict[str, Any]:
    """Get all system information in a single data structure"""
    system_info = {}
    if drivers.is_nvidia():
        system_info["nvidia_driver"] = drivers.get_nvidia_driver_info()
        system_info["nvidia_gpus"] = [drivers.get_nvidia_gpu_info(gpu_id) for gpu_id in drivers.get_nvidia_gpu_ids()]
    system_info["gpus"] = [drivers.get_gpu_info(gpu) for gpu in drivers.get_gpu_cards()]
    system_info["env"] = dict(os.environ)
    system_info["missing_libs"] = LINUX_SYSTEM.get_missing_libs()
    system_info["cpus"] = LINUX_SYSTEM.get_cpus()
    system_info["drives"] = LINUX_SYSTEM.get_drives()
    system_info["ram"] = LINUX_SYSTEM.get_ram_info()
    system_info["dist"] = LINUX_SYSTEM.get_dist_info()
    system_info["arch"] = LINUX_SYSTEM.get_arch()
    system_info["kernel"] = LINUX_SYSTEM.get_kernel_version()
    system_info["glxinfo"] = glxinfo.GlxInfo().as_dict()
    return system_info


def gather_system_info_dict() -> dict[str, Any]:
    """Get all relevant system information already formatted as a string"""
    system_info = gather_system_info()
    system_info_readable = {}
    # Add system information
    system_dict = {}
    system_dict["OS"] = " ".join(x for x in system_info["dist"] if x)
    system_dict["Arch"] = system_info["arch"]
    system_dict["Kernel"] = system_info["kernel"]
    system_dict["Desktop"] = system_info["env"].get("XDG_CURRENT_DESKTOP", "Not found")
    system_dict["Display Server"] = system_info["env"].get("XDG_SESSION_TYPE", "Not found")
    system_info_readable["System"] = system_dict
    # Add Lutris information
    lutris_dict = {}
    lutris_dict["Lutris Version"] = settings.VERSION
    lutris_dict["Python Version"] = sys.version
    lutris_dict["Default Wine version"] = get_default_runner_wine_version()
    system_info_readable["Lutris"] = lutris_dict
    # Add CPU information
    cpu_dict = {}
    cpu_dict["Vendor"] = system_info["cpus"][0].get("vendor_id", "Vendor unavailable")
    cpu_dict["Model"] = system_info["cpus"][0].get("model name", "Model unavailable")
    cpu_dict["Physical cores"] = system_info["cpus"][0].get("cpu cores", "Physical cores unavailable")
    cpu_dict["Logical cores"] = system_info["cpus"][0].get("siblings", "Logical cores unavailable")
    system_info_readable["CPU"] = cpu_dict
    # Add memory information
    ram_dict = {}
    ram_dict["RAM"] = "%0.1f GB" % (float(system_info["ram"]["MemTotal"]) / 1024 / 1024)
    ram_dict["Swap"] = "%0.1f GB" % (float(system_info["ram"]["SwapTotal"]) / 1024 / 1024)
    system_info_readable["Memory"] = ram_dict
    # Add graphics information
    graphics_dict = {}
    if LINUX_SYSTEM.glxinfo:
        graphics_dict["Vendor"] = system_info["glxinfo"].get("opengl_vendor", "Vendor unavailable")
        graphics_dict["OpenGL Renderer"] = system_info["glxinfo"].get("opengl_renderer", "OpenGL Renderer unavailable")
        graphics_dict["OpenGL Version"] = system_info["glxinfo"].get("opengl_version", "OpenGL Version unavailable")
        graphics_dict["OpenGL Core"] = system_info["glxinfo"].get(
            "opengl_core_profile_version", "OpenGL core unavailable"
        )
        graphics_dict["OpenGL ES"] = system_info["glxinfo"].get("opengl_es_profile_version", "OpenGL ES unavailable")
    else:
        graphics_dict["Vendor"] = "Unable to obtain glxinfo"
    # check Vulkan support
    if vkquery.is_vulkan_supported():
        graphics_dict["Vulkan Version"] = vkquery.format_version(vkquery.get_vulkan_api_version())

        graphics_dict["Vulkan Drivers"] = ", ".join(
            {"%s (%s)" % (name, vkquery.format_version(version)) for name, version in vkquery.get_device_info()}
        )
    else:
        graphics_dict["Vulkan"] = "Not Supported"
    system_info_readable["Graphics"] = graphics_dict
    return system_info_readable


def get_terminal_apps() -> list[str]:
    """Return the list of installed terminal emulators"""
    return LINUX_SYSTEM.get_terminals()


def get_default_terminal() -> str | None:
    """Return the default terminal emulator, or None if none found."""
    terms = get_terminal_apps()
    if terms:
        return terms[0]
    return None


def get_required_default_terminal() -> str:
    """Return the default terminal emulator, or raises MisconfigurationError if none can be
    found."""
    term = get_default_terminal()
    if term:
        return term
    raise MisconfigurationError(_("No terminal emulator could be detected."))
