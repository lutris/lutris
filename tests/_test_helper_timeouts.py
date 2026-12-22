"""Lutris runs small helper programs to query or set things. One that hangs must not hang Lutris."""

import os
import subprocess
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from lutris.runner_interpreter import _get_gamescope_fsr_option
from lutris.runners.mednafen import mednafen
from lutris.runners.scummvm import scummvm
from lutris.runners.snes9x import snes9x
from lutris.util import system
from lutris.util.graphics import xrandr
from lutris.util.test_config import setup_test_environment
from lutris.util.wine import fsync

setup_test_environment()

HANG_SECONDS = 10
real_popen_communicate = subprocess.Popen.communicate


def impatient_communicate(process, input=None, timeout=None):  # pylint: disable=redefined-builtin
    """Shorten the timeouts Lutris asks for, but leave commands without a timeout to hang."""
    return real_popen_communicate(process, input=input, timeout=None if timeout is None else 0.2)


class TestHangingHelpers(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.bin_dir = temp_dir.name
        for patcher in (
            patch.object(subprocess.Popen, "communicate", impatient_communicate),
            patch.dict(os.environ, {"PATH": self.bin_dir + os.pathsep + os.environ["PATH"]}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def hanging_program(self, name):
        path = os.path.join(self.bin_dir, name)
        with open(path, "w", encoding="utf-8") as script:
            script.write("#!/bin/sh\nexec sleep %d\n" % HANG_SECONDS)
        os.chmod(path, 0o755)
        return path

    def run_impatiently(self, function, *args):
        start_time = time.monotonic()
        try:
            return function(*args)
        finally:
            self.assertLess(time.monotonic() - start_time, HANG_SECONDS / 2)

    def test_scummvm_game_list(self):
        command = [self.hanging_program("scummvm")]
        with patch.object(scummvm, "get_command", return_value=command):
            self.assertEqual(self.run_impatiently(scummvm().get_game_list), [])

    def test_mednafen_joysticks(self):
        program = self.hanging_program("mednafen")
        with (
            patch.object(mednafen, "is_installed", return_value=True),
            patch.object(mednafen, "get_executable", return_value=program),
        ):
            self.assertEqual(self.run_impatiently(mednafen().find_joysticks), [])

    def test_snes9x_config_creation(self):
        command = [self.hanging_program("snes9x")]
        with (
            patch.object(snes9x, "get_command", return_value=command),
            patch.dict(os.environ, {"HOME": self.bin_dir}),
        ):
            self.run_impatiently(snes9x().set_option, "full_screen_on_open", "1")

    def test_gamescope_help(self):
        self.hanging_program("gamescope")
        _get_gamescope_fsr_option.cache_clear()
        self.addCleanup(_get_gamescope_fsr_option.cache_clear)
        self.assertEqual(self.run_impatiently(_get_gamescope_fsr_option), ["-U"])

    def test_resolution_change(self):
        program = self.hanging_program("xrandr")
        output = xrandr.Output("DP-1", "1920x1080", "0x0", "normal", True, "60.00", "1920x1080")
        with patch.object(xrandr, "_get_xrandr_command", return_value=program):
            self.run_impatiently(xrandr.change_resolution, [output])

    def test_keyboard_layout(self):
        for name in ("setxkbmap", "xkbcomp"):
            with self.subTest(hanging=name):
                for other in ("setxkbmap", "xkbcomp"):
                    path = self.hanging_program(other)
                    if other != name:
                        with open(path, "w", encoding="utf-8") as script:
                            script.write("#!/bin/sh\necho keymap\n")
                self.run_impatiently(system.set_keyboard_layout, "us")

    def test_process_lookup(self):
        self.hanging_program("pgrep")
        self.assertIsNone(self.run_impatiently(system.get_pid, "steam"))
        self.assertFalse(self.run_impatiently(system.is_process_running, "steam"))

    def test_syscall_number(self):
        self.hanging_program("cpp")
        with self.assertRaises(RuntimeError):
            self.run_impatiently(fsync._get_syscall_nr_from_headers, "futex")


class TestKeyboardLayout(TestCase):
    def test_layout_is_passed_on_to_xkbcomp(self):
        with (
            patch.object(system, "execute", return_value="xkb_keymap {\n};"),
            patch.object(system.subprocess, "run") as run,
        ):
            system.set_keyboard_layout("us")
        self.assertEqual(run.call_args.args[0][0], "xkbcomp")
        self.assertEqual(run.call_args.kwargs["input"], "xkb_keymap {\n};\n")
