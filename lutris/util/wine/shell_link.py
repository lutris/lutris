"""Reads Windows shortcuts (.lnk files), following the [MS-SHLLINK] specification.

Only the fields needed to launch the target are read: its local path, the working
directory and the command line arguments."""

import glob
import os
import struct
from dataclasses import dataclass

from lutris.util import system
from lutris.util.wine.prefix import is_prefix

HEADER_SIZE = 0x4C
LINK_CLSID = bytes.fromhex("0114020000000000c000000000000046")

HAS_LINK_TARGET_ID_LIST = 0x01
HAS_LINK_INFO = 0x02
HAS_NAME = 0x04
HAS_RELATIVE_PATH = 0x08
HAS_WORKING_DIR = 0x10
HAS_ARGUMENTS = 0x20
HAS_ICON_LOCATION = 0x40
IS_UNICODE = 0x80

VOLUME_ID_AND_LOCAL_BASE_PATH = 0x01

# Where installers put their shortcuts, relative to a prefix's drive_c
SHORTCUT_PATTERNS = (
    "users/*/Desktop/*.lnk",
    "users/*/AppData/Roaming/Microsoft/Windows/Start Menu/**/*.lnk",
    "ProgramData/Microsoft/Windows/Start Menu/**/*.lnk",
)


@dataclass
class ShellLink:
    target: str = ""  # A Windows path, like C:\Games\Game\game.exe
    working_dir: str = ""
    arguments: str = ""


def _read_null_terminated(data: bytes, offset: int, unicode: bool) -> str:
    if unicode:
        end = offset
        while data[end : end + 2] not in (b"\0\0", b""):
            end += 2
        return data[offset:end].decode("utf-16-le")
    end = data.index(b"\0", offset)
    return data[offset:end].decode("cp1252", errors="replace")


def _read_link_info(data: bytes, offset: int) -> str:
    """Returns the local path stored in a LinkInfo structure, or "" if it has none."""
    header_size, flags = struct.unpack_from("<II", data, offset + 4)
    if not flags & VOLUME_ID_AND_LOCAL_BASE_PATH:
        return ""
    base_path_offset, _network_offset, suffix_offset = struct.unpack_from("<III", data, offset + 16)
    if header_size >= 0x24:
        unicode_base_offset, unicode_suffix_offset = struct.unpack_from("<II", data, offset + 28)
        base_path = _read_null_terminated(data, offset + unicode_base_offset, unicode=True)
        suffix = _read_null_terminated(data, offset + unicode_suffix_offset, unicode=True)
    else:
        base_path = _read_null_terminated(data, offset + base_path_offset, unicode=False)
        suffix = _read_null_terminated(data, offset + suffix_offset, unicode=False)
    if suffix and base_path and not base_path.endswith("\\"):
        base_path += "\\"
    return base_path + suffix


def parse_shell_link(data: bytes) -> ShellLink | None:
    """Parses the contents of a .lnk file; returns None if it isn't a valid one."""
    try:
        header_size, clsid, flags = struct.unpack_from("<I16sI", data, 0)
        if header_size != HEADER_SIZE or clsid != LINK_CLSID:
            return None
        link = ShellLink()
        offset = HEADER_SIZE
        if flags & HAS_LINK_TARGET_ID_LIST:
            (id_list_size,) = struct.unpack_from("<H", data, offset)
            offset += 2 + id_list_size
        if flags & HAS_LINK_INFO:
            link.target = _read_link_info(data, offset)
            (link_info_size,) = struct.unpack_from("<I", data, offset)
            offset += link_info_size

        unicode = bool(flags & IS_UNICODE)
        for flag in (HAS_NAME, HAS_RELATIVE_PATH, HAS_WORKING_DIR, HAS_ARGUMENTS, HAS_ICON_LOCATION):
            if not flags & flag:
                continue
            (length,) = struct.unpack_from("<H", data, offset)
            offset += 2
            size = length * 2 if unicode else length
            raw = data[offset : offset + size]
            if len(raw) != size:
                return None
            offset += size
            value = raw.decode("utf-16-le") if unicode else raw.decode("cp1252", errors="replace")
            # The specification says these strings are not null-terminated, but Wine
            # counts a terminating null in their length.
            value = value.rstrip("\0")
            if flag == HAS_WORKING_DIR:
                link.working_dir = value
            elif flag == HAS_ARGUMENTS:
                link.arguments = value
        return link
    except (struct.error, ValueError, UnicodeDecodeError):
        return None


def read_shell_link(path: str) -> ShellLink | None:
    try:
        with open(path, "rb") as link_file:
            return parse_shell_link(link_file.read())
    except OSError:
        return None


def windows_to_unix_path(windows_path: str, prefix_path: str) -> str:
    """Maps an absolute Windows path to a file in a Wine prefix, through the prefix's
    drive mappings; returns "" when the path isn't on a drive the prefix maps."""
    if len(windows_path) < 3 or windows_path[1:3] != ":\\":
        return ""
    drive = windows_path[0].lower()
    drive_path = os.path.join(prefix_path, "dosdevices", drive + ":")
    if not os.path.isdir(drive_path):
        if drive != "c":
            return ""
        drive_path = os.path.join(prefix_path, "drive_c")
    parts = [part for part in windows_path[3:].split("\\") if part]
    unix_path = os.path.join(os.path.realpath(drive_path), *parts)
    # Windows paths are case-insensitive, and shortcuts don't always use the case on disk.
    return system.fix_path_case(unix_path)


def _path_in_prefix(path: str, prefix_path: str) -> str:
    """Returns `path` with links resolved, but spelled from `prefix_path` as given, or ""
    if it's outside the prefix. Paths in a game's config must start with the game's
    directory as Lutris knows it, or moving the game won't update them."""
    real_prefix = os.path.realpath(prefix_path)
    real_path = os.path.realpath(path)
    if not real_path.startswith(real_prefix + os.sep):
        return ""
    return os.path.join(prefix_path, os.path.relpath(real_path, real_prefix))


def find_prefix_shortcuts(prefix_path: str) -> list[tuple[str, ShellLink, str]]:
    """Returns the shortcuts on the desktops and in the Start Menus of a Wine prefix
    whose target is a file inside the prefix, as (shortcut path, ShellLink, target path)."""
    if not is_prefix(prefix_path):
        return []
    drive_c = os.path.join(prefix_path, "drive_c")
    shortcuts = {}
    for pattern in SHORTCUT_PATTERNS:
        for found in glob.glob(os.path.join(glob.escape(drive_c), pattern), recursive=True):
            # A Desktop folder can be a link to the user's own desktop, where other
            # prefixes leave their shortcuts too. Lutris also links the user's own name
            # to Proton's 'steamuser', so the same shortcut can turn up twice.
            shortcut = _path_in_prefix(found, prefix_path)
            if not shortcut or shortcut in shortcuts:
                continue
            link = read_shell_link(shortcut)
            if not link or not link.target:
                continue
            target = windows_to_unix_path(link.target, prefix_path)
            target = target and _path_in_prefix(target, prefix_path)
            if target and os.path.isfile(target):
                shortcuts[shortcut] = (shortcut, link, target)
    return list(shortcuts.values())
