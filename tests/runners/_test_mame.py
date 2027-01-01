import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from lutris.runners import mame as mame_module
from lutris.runners.mame import mame
from lutris.util.test_config import setup_test_environment

setup_test_environment()

SYSTEMS = {"a2600": {"manufacturer": "Atari", "description": "Atari 2600 (NTSC)", "year": "1977"}}


class TestMachinePlatform(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.systems_path = os.path.join(temp_dir.name, "systems.json")
        for patcher in (
            patch.object(mame, "SYSTEMS_PATH", self.systems_path),
            patch.object(mame_module, "get_supported_systems", return_value=SYSTEMS),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        mame_module._get_machine_mapping.cache_clear()
        self.addCleanup(mame_module._get_machine_mapping.cache_clear)

    def get_platform(self, machine):
        runner = mame()
        runner.config = MagicMock()
        runner.config.game_config = {"machine": machine}
        return runner.get_platform()

    def test_platform_found_after_systems_cache_is_built(self):
        """A lookup made before the systems cache exists must not hide it once it is built."""
        with patch("lutris.util.jobs.AsyncCall") as async_call:
            self.assertEqual(self.get_platform("a2600"), "")
        # The background build finishes: systems.json now exists, and the completion callback fires.
        with open(self.systems_path, "w", encoding="utf-8") as systems_file:
            systems_file.write("{}")
        on_loaded = async_call.call_args.args[1]
        on_loaded(True, None)
        self.assertEqual(self.get_platform("a2600"), "Atari 2600 (NTSC)")


class TestUserFiles(unittest.TestCase):
    """MAME keeps the user's files in ~/.mame, and nothing in the runner directory."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.config_dir = os.path.join(temp_dir.name, ".mame")
        self.runner_dir = os.path.join(temp_dir.name, "runners")
        self.build_dir = os.path.join(self.runner_dir, "mame")
        self.executable = os.path.join(self.build_dir, "mame")
        os.makedirs(self.build_dir)
        with open(self.executable, "w", encoding="utf-8") as executable:
            executable.write("")
        for patcher in (
            patch.object(mame_module, "MAME_CONFIG_DIR", self.config_dir),
            patch.object(mame_module.settings, "RUNNER_DIR", self.runner_dir),
            patch.object(mame_module.runtime, "get_env", return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def get_runner(self):
        runner = mame()
        runner.config = MagicMock()
        runner.config.game_config = {"main_file": "/roms/pacman.zip"}
        runner.config.runner_config = {}
        return runner

    def write_file(self, *path_parts, content=""):
        path = os.path.join(*path_parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as written_file:
            written_file.write(content)
        return path

    def prelaunch(self):
        with patch.object(mame_module.system, "execute") as execute:
            self.get_runner().prelaunch()
        return execute

    def get_option(self, command, option):
        return command[command.index(option) + 1]

    def test_config_is_created_in_the_config_dir(self):
        """-createconfig writes mame.ini to its working directory, so it must run in ~/.mame."""
        execute = self.prelaunch()
        execute.assert_called_once()
        self.assertEqual(execute.call_args.kwargs["cwd"], self.config_dir)
        self.assertTrue(os.path.isdir(self.config_dir))
        self.assertEqual(os.listdir(self.build_dir), ["mame"])

    def test_existing_config_is_not_recreated(self):
        self.write_file(self.config_dir, "mame.ini")
        self.prelaunch().assert_not_called()

    def test_mame_runs_from_the_config_dir(self):
        """The folders MAME writes to are relative to its working directory."""
        runner = self.get_runner()
        self.assertTrue(runner.has_working_dir)
        self.assertEqual(runner.working_dir, self.config_dir)
        self.assertEqual(self.get_option(runner.play()["command"], "-inipath"), self.config_dir)

    def test_mame_finds_the_files_of_its_build(self):
        command = self.get_runner().play()["command"]
        self.assertEqual(command[0], self.executable)
        self.assertEqual(self.get_option(command, "-hashpath"), os.path.join(self.build_dir, "hash"))
        self.assertEqual(self.get_option(command, "-bgfx_path"), os.path.join(self.build_dir, "bgfx"))
        self.assertEqual(self.get_option(command, "-artpath"), "artwork;" + os.path.join(self.build_dir, "artwork"))

    def test_mame_finds_the_files_of_a_versioned_build(self):
        os.remove(self.executable)
        version_dir = os.path.join(self.build_dir, "0.270-x86_64")
        executable = self.write_file(version_dir, "mame")
        runner = self.get_runner()
        runner.config.runner_config = {"crt": True}
        command = runner.play()["command"]
        self.assertEqual(command[0], executable)
        self.assertEqual(self.get_option(command, "-hashpath"), os.path.join(version_dir, "hash"))
        self.assertTrue(self.get_option(command, "-glsl_shader_mame0").startswith(version_dir + os.sep))

    def test_other_mame_builds_find_their_own_files(self):
        """Lutris doesn't know the layout of a MAME it didn't install."""
        custom_executable = self.write_file(self.runner_dir, "..", "custom", "mame")
        runner = self.get_runner()
        runner.config.runner_config = {"runner_executable": custom_executable}
        command = runner.play()["command"]
        self.assertNotIn("-hashpath", command)
        self.assertEqual(self.get_option(command, "-inipath"), self.config_dir)

    def test_user_files_are_moved_out_of_the_runner_dir(self):
        """Older versions of Lutris left the config and the saves in the runner directory."""
        self.write_file(self.build_dir, "mame.ini", content="legacy")
        self.write_file(self.build_dir, "nvram", "pacman", "nvram")
        self.write_file(self.build_dir, "hash", "nes.xml")

        self.prelaunch().assert_not_called()

        with open(os.path.join(self.config_dir, "mame.ini"), encoding="utf-8") as ini_file:
            self.assertEqual(ini_file.read(), "legacy")
        self.assertTrue(os.path.isfile(os.path.join(self.config_dir, "nvram", "pacman", "nvram")))
        self.assertEqual(sorted(os.listdir(self.build_dir)), ["hash", "mame"])

    def test_user_files_in_the_config_dir_are_not_overwritten(self):
        self.write_file(self.config_dir, "mame.ini", content="current")
        self.write_file(self.config_dir, "cfg", "pacman.cfg", content="current")
        self.write_file(self.build_dir, "mame.ini", content="legacy")
        self.write_file(self.build_dir, "cfg", "pacman.cfg", content="legacy")
        self.write_file(self.build_dir, "cfg", "galaga.cfg", content="legacy")

        self.prelaunch()

        for name in ("mame.ini", os.path.join("cfg", "pacman.cfg")):
            with open(os.path.join(self.config_dir, name), encoding="utf-8") as kept_file:
                self.assertEqual(kept_file.read(), "current")
        self.assertTrue(os.path.isfile(os.path.join(self.config_dir, "cfg", "galaga.cfg")))
        self.assertTrue(os.path.isfile(os.path.join(self.build_dir, "cfg", "pacman.cfg")))
