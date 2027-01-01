import os
from contextlib import contextmanager
from itertools import permutations
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lutris.util.game_finder import find_linux_game_executable, find_windows_game_executable
from tests.util.wine._test_shell_link import make_shell_link

# Magic strings as libmagic reports them for a typical Unity build.
WINDOWS_UNITY_BUILD = {
    "StillLeben.exe": "PE32+ executable (GUI) x86-64, for MS Windows, 8 sections",
    "UnityCrashHandler64.exe": "PE32+ executable (GUI) x86-64, for MS Windows, 6 sections",
    "UnityPlayer.dll": "PE32+ executable (DLL) (GUI) x86-64, for MS Windows, 6 sections",
}

LINUX_UNITY_BUILD = {
    "StillLeben.x86_64": "ELF 64-bit LSB executable, x86-64, version 1 (SYSV), dynamically linked",
    "UnityPlayer.so": "ELF 64-bit LSB shared object, x86-64, version 1 (SYSV), dynamically linked",
    "UnityPlayer_s.debug": (
        "ELF 64-bit LSB shared object, x86-64, version 1 (SYSV), dynamically linked, with debug_info, not stripped"
    ),
}


class GameFinderTestCase(TestCase):
    """Lays out a game directory and fakes libmagic for the files in it."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)

    @contextmanager
    def game_folder(self, file_types, order=None, dir_name="game"):
        """Creates the files of `file_types` in a folder called `dir_name`, and forces
        os.walk to list them in `order` (defaulting to the order of `file_types`)."""
        game_dir = os.path.join(self.tmp_dir.name, dir_name)
        os.makedirs(game_dir, exist_ok=True)
        for name in file_types:
            with open(os.path.join(game_dir, name), "wb"):
                pass

        def fake_from_file(path, **_kwargs):
            file_type = file_types[os.path.basename(path)]
            if isinstance(file_type, Exception):
                raise file_type  # libmagic can't read it, like a broken link
            return file_type

        walk_result = [(game_dir, [], list(order or file_types))]
        with patch("lutris.util.magic.from_file", fake_from_file):
            with patch("os.walk", return_value=walk_result):
                yield game_dir


class TestFindWindowsGameExecutable(GameFinderTestCase):
    def test_unity_build_picks_the_game_not_the_crash_handler(self):
        """Issue #6881: UnityCrashHandler64.exe or UnityPlayer.dll gets picked over the
        game's own exe, depending on the order the filesystem lists them in."""
        for order in permutations(WINDOWS_UNITY_BUILD):
            with self.subTest(order=order):
                with self.game_folder(WINDOWS_UNITY_BUILD, order) as game_dir:
                    found = find_windows_game_executable(game_dir)
                self.assertEqual(os.path.basename(found), "StillLeben.exe")

    def test_executable_named_after_its_folder_wins(self):
        file_types = {
            "launcher.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "Still Leben.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "zzz.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
        }
        with self.game_folder(file_types, dir_name="still-leben") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "Still Leben.exe")

    def test_longest_name_wins_when_nothing_matches_the_folder(self):
        file_types = {
            "app.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "TheGreatEscape.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
        }
        with self.game_folder(file_types, dir_name="unrelated") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "TheGreatEscape.exe")

    def test_spaces_and_punctuation_count_towards_the_length(self):
        file_types = {
            "Startup.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "A-B-C-D-E.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
        }
        with self.game_folder(file_types, dir_name="unrelated") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "A-B-C-D-E.exe")

    def test_falls_back_to_alphabetical_order_for_names_of_equal_length(self):
        file_types = {
            "zzz.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "aaa.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
        }
        with self.game_folder(file_types, dir_name="unrelated") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "aaa.exe")

    def test_length_does_not_override_a_folder_name_match(self):
        file_types = {
            "Escape.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
            "SomeVeryLongLauncherName.exe": "PE32+ executable (GUI) x86-64, for MS Windows",
        }
        with self.game_folder(file_types, dir_name="escape") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "Escape.exe")

    def test_dlls_are_never_candidates(self):
        file_types = {"UnityPlayer.dll": "PE32+ executable (DLL) (GUI) x86-64, for MS Windows"}
        with self.game_folder(file_types) as game_dir:
            self.assertEqual(find_windows_game_executable(game_dir), "")


class TestFindLinuxGameExecutable(GameFinderTestCase):
    def test_unity_build_picks_the_game_not_the_engine_or_debug_symbols(self):
        """Issue #6881: UnityPlayer_s.debug gets picked over the game's own binary."""
        for order in permutations(LINUX_UNITY_BUILD):
            with self.subTest(order=order):
                with self.game_folder(LINUX_UNITY_BUILD, order) as game_dir:
                    found = find_linux_game_executable(game_dir)
                self.assertEqual(os.path.basename(found), "StillLeben.x86_64")

    def test_executable_named_after_its_folder_wins(self):
        file_types = {
            "zzz.x86_64": "ELF 64-bit LSB executable, x86-64, version 1 (SYSV)",
            "StillLeben.x86_64": "ELF 64-bit LSB executable, x86-64, version 1 (SYSV)",
        }
        with self.game_folder(file_types, dir_name="still-leben") as game_dir:
            found = find_linux_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.x86_64")

    def test_pie_executables_are_detected(self):
        """libmagic 5.33 and later report PIE binaries as 'pie executable', which matches
        neither of the substrings the finder originally looked for."""
        file_types = {
            "StillLeben.x86_64": (
                "ELF 64-bit LSB pie executable, x86-64, version 1 (SYSV), dynamically linked, "
                "interpreter /lib64/ld-linux-x86-64.so.2, stripped"
            ),
        }
        with self.game_folder(file_types) as game_dir:
            found = find_linux_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.x86_64")

    def test_shared_libraries_are_excluded_by_name(self):
        file_types = {
            "StillLeben.x86_64": "ELF 64-bit LSB pie executable, x86-64, version 1 (SYSV)",
            "libsteam_api.so": "ELF 64-bit LSB shared object, x86-64, version 1 (SYSV)",
            "libfmod.so.13": "ELF 64-bit LSB shared object, x86-64, version 1 (SYSV)",
        }
        with self.game_folder(file_types) as game_dir:
            found = find_linux_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.x86_64")

    def test_shared_objects_are_a_last_resort_not_a_first_choice(self):
        """Old libmagic reports PIE executables as shared objects, so an unnamed one is
        still usable -- but only when there is no real executable to prefer."""
        file_types = {
            "StillLeben": "ELF 64-bit LSB shared object, x86-64, version 1 (SYSV)",
            "helper.x86_64": "ELF 64-bit LSB executable, x86-64, version 1 (SYSV)",
        }
        with self.game_folder(file_types) as game_dir:
            self.assertEqual(os.path.basename(find_linux_game_executable(game_dir)), "helper.x86_64")

        file_types.pop("helper.x86_64")
        with self.game_folder(file_types) as game_dir:
            self.assertEqual(os.path.basename(find_linux_game_executable(game_dir)), "StillLeben")

    def test_shell_scripts_still_take_priority_over_binaries(self):
        file_types = {
            "start.sh": "POSIX shell script executable (binary data)",
            "StillLeben.x86_64": "ELF 64-bit LSB executable, x86-64, version 1 (SYSV)",
        }
        with self.game_folder(file_types, dir_name="still-leben") as game_dir:
            found = find_linux_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "start.sh")


class TestFilesLibmagicCannotRead(GameFinderTestCase):
    """A broken link, say to a system library the game expects, must not end the search."""

    def test_linux_search_skips_unreadable_files(self):
        file_types = {
            "aaa-broken-link": FileNotFoundError("No such file or directory"),
            "StillLeben.x86_64": LINUX_UNITY_BUILD["StillLeben.x86_64"],
        }
        with self.game_folder(file_types) as game_dir:
            found = find_linux_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.x86_64")

    def test_windows_search_skips_unreadable_files(self):
        file_types = {
            "aaa-unreadable.exe": PermissionError("Permission denied"),
            "StillLeben.exe": WINDOWS_UNITY_BUILD["StillLeben.exe"],
        }
        with self.game_folder(file_types) as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.exe")


class TestExcludedFolders(GameFinderTestCase):
    def test_game_inside_a_folder_called_windows_is_searched(self):
        with self.game_folder(WINDOWS_UNITY_BUILD, dir_name="windows/stillleben") as game_dir:
            found = find_windows_game_executable(game_dir)
        self.assertEqual(os.path.basename(found), "StillLeben.exe")


class TestInstallerShortcuts(TestCase):
    """Installers create shortcuts to the game on the desktop and in the Start Menu, which
    are under 'users' and 'ProgramData', the folders the search through the prefix skips."""

    GUI_EXE = "PE32+ executable (GUI) x86-64, for MS Windows"

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.prefix = os.path.join(self.tmp_dir.name, "my-game")
        self.drive_c = os.path.join(self.prefix, "drive_c")
        self.desktop = os.path.join(self.drive_c, "users", "user", "Desktop")
        self.start_menu = os.path.join(self.drive_c, "ProgramData", "Microsoft", "Windows", "Start Menu", "Programs")
        os.makedirs(self.drive_c)
        open(os.path.join(self.prefix, "user.reg"), "w").close()
        magic_patch = patch("lutris.util.magic.from_file", self.fake_from_file)
        magic_patch.start()
        self.addCleanup(magic_patch.stop)

    @staticmethod
    def fake_from_file(path, **_kwargs):
        if path.lower().endswith(".lnk"):
            return "MS Windows shortcut, Item id list present"
        if path.lower().endswith(".exe"):
            return TestInstallerShortcuts.GUI_EXE
        return "data"

    def add_exe(self, windows_path):
        path = os.path.join(self.drive_c, *windows_path[3:].split("\\"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").close()
        return path

    def add_shortcut(self, folder, name, target, arguments=""):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name + ".lnk"), "wb") as link_file:
            link_file.write(make_shell_link(target, arguments=arguments))
        return os.path.join(folder, name + ".lnk")

    def test_shortcut_target_beats_an_executable_found_earlier(self):
        """The prefix search reaches the launcher first, but the installer's shortcuts
        point to the game's binary, one folder deeper."""
        self.add_exe("C:\\Games\\MyGame\\Launcher.exe")
        target = "C:\\Games\\MyGame\\Binaries\\MyGame.exe"
        game_exe = self.add_exe(target)
        self.add_exe("C:\\Games\\MyGame\\unins000.exe")
        self.add_shortcut(self.desktop, "My Game", target)
        menu = os.path.join(self.start_menu, "My Game")
        self.add_shortcut(menu, "My Game", target)
        self.add_shortcut(menu, "Uninstall My Game", "C:\\Games\\MyGame\\unins000.exe")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_shortcut_named_after_the_game_wins(self):
        self.add_exe("C:\\Games\\MyGame\\Editor.exe")
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.start_menu, "My Game Editor", "C:\\Games\\MyGame\\Editor.exe")
        self.add_shortcut(self.start_menu, "My Game", "C:\\Games\\MyGame\\Game.exe")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_target_of_more_shortcuts_wins_when_no_name_matches(self):
        self.add_exe("C:\\Games\\MyGame\\Editor.exe")
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.start_menu, "Level Editor", "C:\\Games\\MyGame\\Editor.exe")
        self.add_shortcut(self.start_menu, "Great Adventure", "C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.desktop, "Great Adventure", "C:\\Games\\MyGame\\Game.exe")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_more_shortcuts_beat_a_name_that_only_starts_with_the_game(self):
        """A tool is named by adding words to the game's name, while the game's own
        shortcut may not start with the name of the folder it's installed to."""
        self.add_exe("C:\\Games\\MyGame\\Editor.exe")
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.start_menu, "My Game Editor", "C:\\Games\\MyGame\\Editor.exe")
        self.add_shortcut(self.start_menu, "Return to My Game", "C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.desktop, "Return to My Game", "C:\\Games\\MyGame\\Game.exe")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_shorter_shortcut_name_wins_a_tie(self):
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_exe("C:\\Games\\MyGame\\Editor.exe")
        self.add_shortcut(self.start_menu, "Great Adventure Editor", "C:\\Games\\MyGame\\Editor.exe")
        self.add_shortcut(self.start_menu, "Great Adventure", "C:\\Games\\MyGame\\Game.exe")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_shortcut_seen_through_a_linked_user_folder_counts_once(self):
        """Lutris links the user's own name to Proton's 'steamuser', which would show a
        tool's desktop shortcut twice and let it tie with the game's two shortcuts."""
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_exe("C:\\Games\\MyGame\\Tool.exe")
        public_desktop = os.path.join(self.drive_c, "users", "Public", "Desktop")
        self.add_shortcut(public_desktop, "Great Adventure", "C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.start_menu, "Great Adventure", "C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.desktop, "Tool", "C:\\Games\\MyGame\\Tool.exe")
        os.symlink("user", os.path.join(self.drive_c, "users", "sist"))
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_shortcut_with_arguments_is_used_itself(self):
        self.add_exe("C:\\Games\\MyGame\\Game.exe")
        shortcut = self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\Game.exe", "-dx12")
        self.assertEqual(find_windows_game_executable(self.prefix), shortcut)

    def test_broken_shortcuts_fall_back_to_the_prefix_search(self):
        game_exe = self.add_exe("C:\\Games\\MyGame\\Game.exe")
        self.add_shortcut(self.desktop, "My Game", "C:\\Games\\MyGame\\Missing.exe")
        self.add_shortcut(self.desktop, "Manual", "C:\\Games\\MyGame\\Manual.pdf")
        self.add_shortcut(self.desktop, "Elsewhere", "Z:\\opt\\game.exe")
        with open(os.path.join(self.desktop, "Garbage.lnk"), "wb") as link_file:
            link_file.write(b"not a shortcut")
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))

    def test_shortcuts_in_a_desktop_linked_out_of_the_prefix_are_ignored(self):
        """When the prefix's Desktop is a link to the user's own, the shortcuts in it may
        belong to another prefix."""
        # Shallower than the other prefix's game, so the prefix search finds it first
        game_exe = self.add_exe("C:\\Games\\Game.exe")
        self.add_exe("C:\\Games\\Other\\Other.exe")
        outside_desktop = os.path.join(self.tmp_dir.name, "Desktop")
        self.add_shortcut(outside_desktop, "My Game", "C:\\Games\\Other\\Other.exe")
        os.makedirs(os.path.dirname(self.desktop))
        os.symlink(outside_desktop, self.desktop)
        found = find_windows_game_executable(self.prefix)
        self.assertEqual(os.path.realpath(found), os.path.realpath(game_exe))
