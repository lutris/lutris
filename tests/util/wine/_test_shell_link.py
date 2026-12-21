import os
import struct
from tempfile import TemporaryDirectory
from unittest import TestCase

from lutris.util.wine.shell_link import (
    HAS_ARGUMENTS,
    HAS_LINK_INFO,
    HAS_LINK_TARGET_ID_LIST,
    HAS_NAME,
    HAS_WORKING_DIR,
    HEADER_SIZE,
    IS_UNICODE,
    LINK_CLSID,
    find_prefix_shortcuts,
    parse_shell_link,
    windows_to_unix_path,
)


def make_shell_link(target="", working_dir="", arguments="", name="", unicode_link_info=False, wine_nulls=True):
    """Builds the bytes of a .lnk file. Like the ones Wine writes, it has an item ID list
    (empty but for its terminator, since it's never read) and counts a terminating null
    in each string."""
    flags = HAS_LINK_TARGET_ID_LIST | IS_UNICODE
    body = struct.pack("<H", 2) + b"\0\0"

    if target:
        flags |= HAS_LINK_INFO
        volume_id = struct.pack("<IIII", 0x11, 3, 0, 0x10) + b"\0"
        if unicode_link_info:
            header_size = 0x24
            strings = volume_id + b"\0\0"  # empty ANSI base path and suffix
            unicode_base = header_size + len(strings)
            strings += target.encode("utf-16-le") + b"\0\0"
            unicode_suffix = header_size + len(strings)
            strings += b"\0\0"
            offsets = (header_size, header_size + len(volume_id), 0, header_size + len(volume_id) + 1)
            extra = struct.pack("<II", unicode_base, unicode_suffix)
        else:
            header_size = 0x1C
            ansi_target = target.encode("cp1252") + b"\0"
            strings = volume_id + ansi_target + b"\0"
            offsets = (header_size, header_size + len(volume_id), 0, header_size + len(volume_id) + len(ansi_target))
            extra = b""
        link_info_size = header_size + len(strings)
        body += struct.pack("<IIII", link_info_size, header_size, 1, *offsets[:1])
        body += struct.pack("<III", *offsets[1:]) + extra + strings

    for flag, value in ((HAS_NAME, name), (HAS_WORKING_DIR, working_dir), (HAS_ARGUMENTS, arguments)):
        if value or wine_nulls:
            flags |= flag
            text = value + "\0" if wine_nulls else value
            body += struct.pack("<H", len(text)) + text.encode("utf-16-le")

    header = struct.pack("<I16sI", HEADER_SIZE, LINK_CLSID, flags).ljust(HEADER_SIZE, b"\0")
    return header + body


class TestParseShellLink(TestCase):
    def test_reads_target_working_dir_and_arguments(self):
        data = make_shell_link("C:\\Games\\Game\\game.exe", "C:\\Games\\Game", "-windowed", name="Play")
        link = parse_shell_link(data)
        self.assertEqual(link.target, "C:\\Games\\Game\\game.exe")
        self.assertEqual(link.working_dir, "C:\\Games\\Game")
        self.assertEqual(link.arguments, "-windowed")

    def test_wine_terminating_nulls_are_stripped(self):
        """Wine counts a null in each string's length, so an empty argument list comes
        out as a single null character unless it's stripped."""
        link = parse_shell_link(make_shell_link("C:\\game.exe", wine_nulls=True))
        self.assertEqual(link.arguments, "")
        self.assertEqual(link.working_dir, "")

    def test_strings_without_terminating_nulls(self):
        data = make_shell_link("C:\\game.exe", "C:\\", "-a -b", wine_nulls=False)
        link = parse_shell_link(data)
        self.assertEqual((link.working_dir, link.arguments), ("C:\\", "-a -b"))

    def test_unicode_local_base_path(self):
        data = make_shell_link("C:\\Spiele\\Großes Abenteuer\\ゲーム.exe", unicode_link_info=True)
        self.assertEqual(parse_shell_link(data).target, "C:\\Spiele\\Großes Abenteuer\\ゲーム.exe")

    def test_shortcut_without_link_info_has_no_target(self):
        """A shortcut can locate its target with an item ID list alone, without the
        LinkInfo structure that holds a path."""
        link = parse_shell_link(make_shell_link(arguments="/S"))
        self.assertEqual(link.target, "")
        self.assertEqual(link.arguments, "/S")

    def test_invalid_data_returns_none(self):
        valid = make_shell_link("C:\\Games\\Game\\game.exe", arguments="-windowed")
        for data in (b"", b"not a shortcut", b"\0" * 200, valid[: HEADER_SIZE + 10], valid[:-3]):
            with self.subTest(data=data[:20]):
                self.assertIsNone(parse_shell_link(data))


class TestWindowsToUnixPath(TestCase):
    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.prefix = self.tmp_dir.name
        self.game_dir = os.path.join(self.prefix, "drive_c", "Games", "Game")
        os.makedirs(self.game_dir)
        open(os.path.join(self.game_dir, "Game.exe"), "wb").close()

    def test_c_drive_without_dosdevices(self):
        found = windows_to_unix_path("C:\\Games\\Game\\Game.exe", self.prefix)
        self.assertEqual(found, os.path.join(os.path.realpath(self.game_dir), "Game.exe"))

    def test_drives_are_mapped_through_dosdevices(self):
        os.makedirs(os.path.join(self.prefix, "dosdevices"))
        os.symlink("../drive_c/Games", os.path.join(self.prefix, "dosdevices", "d:"))
        found = windows_to_unix_path("D:\\Game\\Game.exe", self.prefix)
        self.assertEqual(found, os.path.join(os.path.realpath(self.game_dir), "Game.exe"))

    def test_case_differences_are_fixed(self):
        found = windows_to_unix_path("c:\\GAMES\\game\\GAME.EXE", self.prefix)
        self.assertEqual(found, os.path.join(os.path.realpath(self.game_dir), "Game.exe"))

    def test_unmapped_drive_or_relative_path_gives_nothing(self):
        self.assertEqual(windows_to_unix_path("E:\\Game.exe", self.prefix), "")
        self.assertEqual(windows_to_unix_path("Games\\Game\\Game.exe", self.prefix), "")
        self.assertEqual(windows_to_unix_path("", self.prefix), "")


class TestFindPrefixShortcuts(TestCase):
    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.prefix = os.path.join(self.tmp_dir.name, "prefix")
        self.drive_c = os.path.join(self.prefix, "drive_c")
        self.desktop = os.path.join(self.drive_c, "users", "user", "Desktop")
        self.start_menu = os.path.join(
            self.drive_c, "ProgramData", "Microsoft", "Windows", "Start Menu", "Programs", "My Game"
        )
        os.makedirs(os.path.join(self.drive_c, "Games", "MyGame"))
        self.game_exe = os.path.join(self.drive_c, "Games", "MyGame", "MyGame.exe")
        open(self.game_exe, "wb").close()
        open(os.path.join(self.prefix, "user.reg"), "w").close()

    def add_shortcut(self, folder, name, target):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + ".lnk")
        with open(path, "wb") as link_file:
            link_file.write(make_shell_link(target))
        return path

    def test_finds_desktop_and_start_menu_shortcuts(self):
        desktop_link = self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        menu_link = self.add_shortcut(self.start_menu, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        self.add_shortcut(self.drive_c, "Not a menu", "C:\\Games\\MyGame\\MyGame.exe")
        found = {(path, target) for path, _link, target in find_prefix_shortcuts(self.prefix)}
        target = os.path.realpath(self.game_exe)
        self.assertEqual(found, {(desktop_link, target), (menu_link, target)})

    def test_shortcuts_without_a_target_in_the_prefix_are_left_out(self):
        self.add_shortcut(self.desktop, "Missing", "C:\\Games\\MyGame\\Missing.exe")
        self.add_shortcut(self.desktop, "Elsewhere", "Z:\\opt\\game.exe")
        self.add_shortcut(self.desktop, "No target", "")
        self.assertEqual(find_prefix_shortcuts(self.prefix), [])

    def test_desktop_linked_out_of_the_prefix_is_left_out(self):
        outside_desktop = os.path.join(self.tmp_dir.name, "Desktop")
        self.add_shortcut(outside_desktop, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        os.makedirs(os.path.dirname(self.desktop))
        os.symlink(outside_desktop, self.desktop)
        self.assertEqual(find_prefix_shortcuts(self.prefix), [])

    def test_shortcut_seen_through_a_linked_user_folder_is_listed_once(self):
        """Lutris links the user's own name to Proton's 'steamuser' in a prefix."""
        self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        os.symlink("user", os.path.join(self.drive_c, "users", "steamuser"))
        self.assertEqual(len(find_prefix_shortcuts(self.prefix)), 1)

    def test_paths_are_spelled_from_the_prefix_path_given(self):
        """Moving a game rewrites the paths in its config that start with the game's
        directory, so a prefix reached through a link must not be resolved away."""
        shortcut = self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        linked_prefix = os.path.join(self.tmp_dir.name, "linked")
        os.symlink(self.prefix, linked_prefix)
        found = find_prefix_shortcuts(linked_prefix)
        expected = (
            os.path.join(linked_prefix, os.path.relpath(shortcut, self.prefix)),
            os.path.join(linked_prefix, "drive_c", "Games", "MyGame", "MyGame.exe"),
        )
        self.assertEqual([(path, target) for path, _link, target in found], [expected])

    def test_folder_that_is_not_a_prefix_is_not_searched(self):
        self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\MyGame.exe")
        os.remove(os.path.join(self.prefix, "user.reg"))
        self.assertEqual(find_prefix_shortcuts(self.prefix), [])
