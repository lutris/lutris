import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.config import LutrisConfig
from lutris.runner_interpreter import get_launch_parameters
from lutris.runners import import_runner
from lutris.runners.wine import wine
from lutris.util import steam_runtime
from lutris.util.steam_runtime import (
    Runtime,
    can_start_runtime_container,
    get_runtime_command,
    get_runtime_env,
    parse_runtime,
)
from lutris.util.test_config import setup_test_environment
from lutris.util.wine import proton

setup_test_environment()

UMU_PATH = "/opt/umu/umu-run"
GAME_COMMAND = ["/games/quake/quake", "-fullscreen"]
LIBRARY_PATHS = ["/games/quake/lib", "/games/quake/lib32"]
# The wrappers enabled by default depend on what the system has installed
NO_WRAPPERS = {"gamemode": False, "mangohud": False, "gamescope": False}


class TestSteamRuntime(TestCase):
    def setUp(self):
        umu_patch = patch.object(proton, "get_umu_path", return_value=UMU_PATH)
        umu_patch.start()
        self.addCleanup(umu_patch.stop)

    def test_parse_runtime(self):
        self.assertEqual(parse_runtime("scout"), Runtime.SCOUT)
        self.assertEqual(parse_runtime(None), Runtime.AUTO)
        self.assertEqual(parse_runtime("nope", default=Runtime.HOST), Runtime.HOST)

    def test_host_commands_are_left_alone(self):
        for runtime in (Runtime.HOST, Runtime.AUTO):
            self.assertEqual(get_runtime_command(runtime, GAME_COMMAND, LIBRARY_PATHS), GAME_COMMAND)
            self.assertEqual(get_runtime_env(runtime), {})

    def test_container_commands_run_through_umu(self):
        for runtime in (Runtime.SCOUT, Runtime.STEAMRT3, Runtime.STEAMRT4):
            self.assertEqual(get_runtime_command(runtime, GAME_COMMAND), [UMU_PATH, *GAME_COMMAND])
            self.assertEqual(get_runtime_env(runtime)["GAMEID"], proton.DEFAULT_GAMEID)

    def test_each_container_has_its_own_environment(self):
        self.assertEqual(get_runtime_env(Runtime.STEAMRT4)["RUNTIMEPATH"], "steamrt4")
        self.assertEqual(get_runtime_env(Runtime.STEAMRT3)["RUNTIMEPATH"], "steamrt3")
        self.assertEqual(get_runtime_env(Runtime.SCOUT)["PROTONPATH"], "umu-scout")
        self.assertNotIn("UMU_NO_PROTON", get_runtime_env(Runtime.SCOUT))

    def test_library_paths_are_set_inside_the_container(self):
        command = get_runtime_command(Runtime.STEAMRT4, GAME_COMMAND, LIBRARY_PATHS)
        self.assertEqual(command[0], UMU_PATH)
        self.assertEqual(command[-len(GAME_COMMAND) :], GAME_COMMAND)
        self.assertIn(":".join(LIBRARY_PATHS), command)


class TestLaunchParameters(TestCase):
    def setUp(self):
        umu_patch = patch.object(proton, "get_umu_path", return_value=UMU_PATH)
        umu_patch.start()
        self.addCleanup(umu_patch.stop)
        # The DLL managers need their runtime components installed, and only affect DLL overrides
        dll_patch = patch.object(wine, "get_dll_managers", return_value={})
        dll_patch.start()
        self.addCleanup(dll_patch.stop)
        # Whether the containers start depends on the machine running the tests
        probe_patch = patch("lutris.runners.runner.can_start_runtime_container", return_value=True)
        self.can_start_container = probe_patch.start()
        self.addCleanup(probe_patch.stop)

    def get_launch_parameters(self, runner_name, system_config, ld_library_path=None):
        runner = import_runner(runner_name)(LutrisConfig(runner_slug=runner_name))
        runner.system_config.update(NO_WRAPPERS)
        runner.system_config.update(system_config)
        gameplay_info = {"command": list(GAME_COMMAND)}
        if ld_library_path:
            gameplay_info["ld_library_path"] = ld_library_path
        return get_launch_parameters(runner, gameplay_info)

    def test_native_games_run_in_scout_by_default(self):
        command, env = self.get_launch_parameters("linux", {})
        self.assertEqual(command, [UMU_PATH, *GAME_COMMAND])
        self.assertEqual(env["PROTONPATH"], "umu-scout")

    def test_native_games_can_run_on_the_host(self):
        command, env = self.get_launch_parameters("linux", {"runtime": Runtime.HOST.value})
        self.assertEqual(command, GAME_COMMAND)
        self.assertNotIn("RUNTIMEPATH", env)
        self.assertNotIn("PROTONPATH", env)

    def test_native_games_run_on_the_host_without_umu(self):
        with patch("lutris.runners.runner.is_runtime_available", return_value=False):
            command, env = self.get_launch_parameters("linux", {})
        self.assertEqual(command, GAME_COMMAND)
        self.assertNotIn("PROTONPATH", env)

    def test_native_games_run_on_the_host_if_the_container_cannot_start(self):
        self.can_start_container.return_value = False
        command, env = self.get_launch_parameters("linux", {})
        self.assertEqual(command, GAME_COMMAND)
        self.assertNotIn("PROTONPATH", env)

    def test_configured_runtime_is_used_even_if_the_container_cannot_start(self):
        self.can_start_container.return_value = False
        command, env = self.get_launch_parameters("linux", {"runtime": Runtime.SCOUT.value})
        self.assertEqual(command, [UMU_PATH, *GAME_COMMAND])
        self.assertEqual(env["PROTONPATH"], "umu-scout")

    def test_other_runners_run_on_the_host_by_default(self):
        # Without a build made for a runtime, whatever the machine running the tests has installed
        with patch.object(import_runner("scummvm"), "get_current_version", return_value=None):
            command, env = self.get_launch_parameters("scummvm", {})
        self.assertEqual(command, GAME_COMMAND)
        self.assertNotIn("PROTONPATH", env)

    def test_game_runs_in_the_configured_runtime(self):
        command, env = self.get_launch_parameters("linux", {"runtime": Runtime.SCOUT.value})
        self.assertEqual(command, [UMU_PATH, *GAME_COMMAND])
        self.assertEqual(env["PROTONPATH"], "umu-scout")

    def test_lutris_libraries_are_not_added_in_a_container(self):
        _command, env = self.get_launch_parameters("linux", {"runtime": Runtime.STEAMRT4.value})
        self.assertNotIn("LD_LIBRARY_PATH", env)

    def test_game_library_path_moves_inside_the_container(self):
        library_path = ":".join(LIBRARY_PATHS)
        command, env = self.get_launch_parameters(
            "linux", {"runtime": Runtime.STEAMRT4.value}, ld_library_path=library_path
        )
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertIn(library_path, command)
        self.assertEqual(command[-len(GAME_COMMAND) :], GAME_COMMAND)

    def test_wrappers_stay_outside_the_container(self):
        command, _env = self.get_launch_parameters(
            "linux", {"runtime": Runtime.STEAMRT4.value, "prefix_command": "nice -n 5"}
        )
        self.assertEqual(command, ["nice", "-n", "5", UMU_PATH, *GAME_COMMAND])

    def test_wine_is_never_wrapped(self):
        command, env = self.get_launch_parameters("wine", {"runtime": Runtime.STEAMRT4.value})
        self.assertEqual(command, GAME_COMMAND)
        self.assertNotIn("RUNTIMEPATH", env)


class TestContainerCheck(TestCase):
    """can_start_runtime_container() runs the checker that comes with the runtimes umu has
    downloaded; these tests stand in a script for it."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.data_home = temp_dir.name
        env_patch = patch.dict(os.environ, {"XDG_DATA_HOME": self.data_home})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        steam_runtime._check_runtime_requirements.cache_clear()
        self.addCleanup(steam_runtime._check_runtime_requirements.cache_clear)

    def add_checker(self, exit_code):
        bin_dir = os.path.join(self.data_home, "umu", "steamrt3", "pressure-vessel", "bin")
        os.makedirs(bin_dir)
        checker_path = os.path.join(bin_dir, "steam-runtime-check-requirements")
        with open(checker_path, "w", encoding="utf-8") as checker:
            checker.write(
                "#!/bin/sh\necho 'Steam now requires user namespaces to be enabled.' >&2\nexit %d\n" % exit_code
            )
        os.chmod(checker_path, 0o755)

    def test_containers_are_assumed_to_start_before_a_runtime_is_downloaded(self):
        self.assertTrue(can_start_runtime_container())

    def test_containers_start_if_the_check_passes(self):
        self.add_checker(0)
        self.assertTrue(can_start_runtime_container())

    def test_checker_is_found_once_umu_downloads_a_runtime(self):
        self.assertTrue(can_start_runtime_container())
        self.add_checker(71)
        with self.assertLogs(steam_runtime.logger, "WARNING"):
            self.assertFalse(can_start_runtime_container())

    def test_containers_cannot_start_if_the_check_fails(self):
        self.add_checker(71)
        with self.assertLogs(steam_runtime.logger, "WARNING") as logs:
            self.assertFalse(can_start_runtime_container())
        self.assertIn("user namespaces", logs.output[0])
