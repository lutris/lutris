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
        self.assertIn("--nosaveoptions", command)
        self.assertEqual(command[command.index("--corelib") + 1], os.path.join(build_dir, "libmupen64plus.so.2"))
        self.assertEqual(command[command.index("--plugindir") + 1], build_dir)
        self.assertEqual(command[command.index("--datadir") + 1], build_dir)
        self.assertEqual(command[-1], self.rom)
        self.assertEqual(runner.working_dir, self.rom_dir)

    def test_files_of_the_build_are_given(self):
        self.assert_build_is_used(os.path.join(self.runner_dir, "mupen64plus"))

    def test_files_of_a_versioned_build_are_given(self):
        self.assert_build_is_used(os.path.join(self.runner_dir, "mupen64plus", "2.6-x86_64"))

    def test_other_builds_find_their_own_files(self):
        custom_executable = self.write_file(self.runner_dir, "..", "custom", "mupen64plus")
        command = self.get_runner({"runner_executable": custom_executable}).play()["command"]
        self.assertEqual(command, [custom_executable, "--osd", "--windowed", self.rom])
