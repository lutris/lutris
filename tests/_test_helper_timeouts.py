"""Lutris runs small helper programs to query or set things. One that hangs must not hang Lutris."""

import os
import subprocess
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from lutris.runner_interpreter import _detect_gamescope_fsr_option, _get_gamescope_fsr_option
from lutris.runners.mednafen import mednafen
from lutris.runners.scummvm import scummvm
from lutris.runners.snes9x import snes9x
from lutris.runners.steam import steam
from lutris.util import display, system
from lutris.util.graphics import xrandr
from lutris.util.test_config import setup_test_environment
from lutris.util.wine import fsync
from lutris.util.wine.wine import is_fsync_supported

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

    def program(self, name, shell_command):
        path = os.path.join(self.bin_dir, name)
        with open(path, "w", encoding="utf-8") as script:
            script.write("#!/bin/sh\n%s\n" % shell_command)
        os.chmod(path, 0o755)
        return path

    def hanging_program(self, name):
        return self.program(name, "exec sleep %d" % HANG_SECONDS)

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

    def test_snes9x_killed_while_writing_its_config(self):
        """An incomplete config file must not remain, as no game would start with it"""
        command = [
            self.program("snes9x", "mkdir ~/.snes9x; echo '<snes9x><pref' > ~/.snes9x/snes9x.xml; exec sleep 10")
        ]
        with (
            patch.object(snes9x, "get_command", return_value=command),
            patch.dict(os.environ, {"HOME": self.bin_dir}),
        ):
            self.run_impatiently(snes9x().set_option, "full_screen_on_open", "1")
        self.assertEqual(os.listdir(os.path.join(self.bin_dir, ".snes9x")), [])

    def test_gamescope_help(self):
        """Current versions fail with the old option -U, so it must not be used after a timeout"""
        _detect_gamescope_fsr_option.cache_clear()
        self.addCleanup(_detect_gamescope_fsr_option.cache_clear)
        self.hanging_program("gamescope")
        self.assertEqual(self.run_impatiently(_get_gamescope_fsr_option), ["-F", "fsr"])
        # The guess is not cached, so an old version is recognized once it answers
        self.program("gamescope", "echo '  -U, --fsr-upscaling' >&2")
        self.assertEqual(_get_gamescope_fsr_option(), ["-U"])
        self.hanging_program("gamescope")
        self.assertEqual(_get_gamescope_fsr_option(), ["-U"])

    def test_resolution_change(self):
        program = self.hanging_program("xrandr")
        output = xrandr.Output("DP-1", "1920x1080", "0x0", "normal", True, "60.00", "1920x1080")
        with patch.object(xrandr, "_get_xrandr_command", return_value=program):
            self.run_impatiently(xrandr.change_resolution, [output])

    def test_keyboard_layout(self):
        for name in ("setxkbmap", "xkbcomp"):
            with self.subTest(hanging=name):
                for other in ("setxkbmap", "xkbcomp"):
                    if other == name:
                        self.hanging_program(other)
                    else:
                        self.program(other, "echo keymap")
                self.run_impatiently(system.set_keyboard_layout, "us")

    def test_process_lookup(self):
        self.hanging_program("pgrep")
        self.assertFalse(self.run_impatiently(system.is_process_running, "steam"))

    def test_slow_process_lookup_does_not_stop_steam(self):
        """Stopping a game must wait for the PID of Steam, or it would kill Steam as well"""
        self.program("pgrep", "sleep 1; echo 1234")
        with patch("lutris.runners.steam.kill_processes") as kill_processes:
            steam().force_stop_game({1234, 5678})
        self.assertEqual(kill_processes.call_args.args[1], {5678})

    def test_fsync_support(self):
        """After a timeout, fsync must not be considered unsupported until Lutris is restarted"""
        for function in (fsync.get_fsync_support, fsync.is_futex_waitv_supported):
            function.cache_clear()
            self.addCleanup(function.cache_clear)

        def get_syscall():
            fsync._get_futex_waitv_syscall_nr()
            return lambda *_args: (0, 0)

        # Only processors that are not in the list need cpp
        with (
            patch.object(fsync, "_NR_FUTEX_WAITV_PER_ARCH", {}),
            patch.object(fsync, "_get_futex_waitv_syscall", get_syscall),
        ):
            self.hanging_program("cpp")
            self.assertFalse(self.run_impatiently(is_fsync_supported))
            self.program("cpp", "echo 449")
            self.assertTrue(is_fsync_supported())

    def test_disable_compositing(self):
        """If we can't tell how to stop the compositor, we must not start a second one after the
        game, and have to look for it again for the next game"""
        display._get_compositor_commands.cache_clear()
        self.addCleanup(display._get_compositor_commands.cache_clear)
        with (
            patch.object(display, "get_desktop_environment", return_value=None),
            patch.object(display, "is_compositing_enabled", return_value=True),
            patch.object(display, "_run_command") as run_command,
        ):
            self.hanging_program("pgrep")
            self.run_impatiently(display.disable_compositing)
            display.enable_compositing()
            run_command.assert_not_called()

            self.program("pgrep", "echo 1234")
            display.disable_compositing()
            display.enable_compositing()
            self.assertEqual(run_command.call_count, 2)


class TestKeyboardLayout(TestCase):
    def test_layout_is_passed_on_to_xkbcomp(self):
        with (
            patch.object(system, "execute", return_value="xkb_keymap {\n};"),
            patch.object(system.subprocess, "run") as run,
        ):
            system.set_keyboard_layout("us")
        self.assertEqual(run.call_args.args[0][0], "xkbcomp")
        self.assertEqual(run.call_args.kwargs["input"], "xkb_keymap {\n};\n")
