import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from lutris import settings
from lutris.runners.mupen64plus import mupen64plus
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestMupen64PlusBuildFiles(unittest.TestCase):
    """Mupen64Plus is told where the files of its build are, so it doesn't have to run
    from the runner directory."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.runner_dir = os.path.join(temp_dir.name, "runners")
        self.rom_dir = os.path.join(temp_dir.name, "roms")
        self.rom = self.write_file(self.rom_dir, "game.z64")
        patcher = patch.object(settings, "RUNNER_DIR", self.runner_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_file(self, *path_parts):
        path = os.path.join(*path_parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as written_file:
            written_file.write("")
        return path

    def get_runner(self, runner_config=None):
        runner = mupen64plus()
        runner.config = MagicMock(game_config={"main_file": self.rom}, runner_config=runner_config or {})
        return runner

    def assert_build_is_used(self, build_dir):
        executable = self.write_file(build_dir, "mupen64plus")
        runner = self.get_runner()
        command = runner.play()["command"]
        self.assertEqual(command[0], executable)
        self.assertNotIn("--nosaveoptions", command)
        self.assertEqual(command[command.index("--corelib") + 1], os.path.join(build_dir, "libmupen64plus.so.2"))
        self.assertEqual(command[command.index("--plugindir") + 1], build_dir)
        self.assertEqual(command[command.index("--datadir") + 1], build_dir)
        self.assertEqual(command[-1], self.rom)
        self.assertEqual(runner.working_dir, self.rom_dir)

    def test_files_of_the_build_are_given_without_a_game(self):
        build_dir = os.path.join(self.runner_dir, "mupen64plus")
        self.write_file(build_dir, "mupen64plus")
        runner = self.get_runner()
        runner.config.system_config = {}
        command = runner.get_run_data()["command"]
        self.assertEqual(command[command.index("--corelib") + 1], os.path.join(build_dir, "libmupen64plus.so.2"))

    def test_files_of_the_build_are_given(self):
        self.assert_build_is_used(os.path.join(self.runner_dir, "mupen64plus"))

    def test_files_of_a_versioned_build_are_given(self):
        self.assert_build_is_used(os.path.join(self.runner_dir, "mupen64plus", "2.6-x86_64"))

    def test_options_are_given_before_the_rom(self):
        self.write_file(self.runner_dir, "mupen64plus", "mupen64plus")
        runner = self.get_runner({"resolution": "1920x1080", "video_plugin": "mupen64plus-video-glide64mk2"})
        runner.config.game_config["args"] = "--emumode 1 --set 'Video-Rice[ScreenUpdateSetting]=1'"
        command = runner.play()["command"]
        self.assertEqual(
            command[command.index("--resolution") :],
            [
                "--resolution",
                "1920x1080",
                "--gfx",
                "mupen64plus-video-glide64mk2",
                "--emumode",
                "1",
                "--set",
                "Video-Rice[ScreenUpdateSetting]=1",
                self.rom,
            ],
        )

    def test_settings_of_mupen64plus_are_kept_by_default(self):
        self.write_file(self.runner_dir, "mupen64plus", "mupen64plus")
        command = self.get_runner().play()["command"]
        for option in ("--resolution", "--gfx"):
            self.assertNotIn(option, command)

    def test_other_builds_find_their_own_files(self):
        custom_executable = self.write_file(self.runner_dir, "..", "custom", "mupen64plus")
        command = self.get_runner({"runner_executable": custom_executable}).play()["command"]
        self.assertEqual(command, [custom_executable, "--osd", "--windowed", self.rom])
