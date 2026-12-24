"""Tests for the Wine runner."""

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.runners import wine as wine_module
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestEnsureClientRunning(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.prefix = temp_dir.name
        self.client_exe = os.path.join(self.prefix, "Battle.net.exe")
        with open(self.client_exe, "w", encoding="utf-8"):
            pass

    def test_client_runs_with_the_games_environment(self):
        # The client launches the game, which inherits the client's environment
        runner = wine_module.wine(prefix=self.prefix, wine_arch="win64")
        game_env = {"DXVK_HUD": "1"}
        with (
            patch.object(wine_module.wine, "get_env", return_value=game_env),
            patch.object(wine_module.wine, "get_executable", return_value="/usr/bin/wine"),
            patch.object(wine_module.system, "is_process_running", return_value=False),
            patch.object(wine_module, "wineexec") as wineexec,
            patch("time.sleep"),
        ):
            runner._ensure_client_running(self.client_exe)

        self.assertEqual(wineexec.call_args.kwargs["env"], game_env)
        self.assertIs(wineexec.call_args.kwargs["runner"], runner)

    def prelaunch(self, executable):
        runner = wine_module.wine(wine_arch="win64")
        runner.config.game_config["client_exe"] = self.client_exe
        with (
            # With no prefix, prelaunch() has nothing to set up but the client
            patch.object(wine_module.wine, "prefix_path", None),
            patch.object(wine_module.wine, "_ensure_client_running") as ensure_client_running,
        ):
            runner.prelaunch(executable)
        return ensure_client_running

    def test_prelaunch_for_the_game_starts_the_client(self):
        self.prelaunch(None).assert_called_once_with(self.client_exe)

    def test_prelaunch_for_the_client_itself_does_not_start_it_again(self):
        # Starting the client runs prelaunch() for it, via wineexec()
        self.prelaunch(self.client_exe).assert_not_called()

    def test_relative_client_exe_without_a_prefix_is_refused(self):
        runner = wine_module.wine(wine_arch="win64")
        runner.config.game_config["client_exe"] = "Battle.net.exe"
        with (
            patch.object(wine_module.wine, "prefix_path", None),
            patch.object(wine_module.wine, "_ensure_client_running") as ensure_client_running,
        ):
            with self.assertRaises(wine_module.MisconfigurationError):
                runner.prelaunch()
        ensure_client_running.assert_not_called()


class TestRunWineTerminal(TestCase):
    def working_dir(self, prefix_path, game_path):
        runner = wine_module.wine(wine_arch="win64")
        with (
            patch.object(wine_module.wine, "prefix_path", prefix_path),
            patch.object(wine_module.wine, "game_path", game_path),
            patch.object(wine_module.wine, "get_env", return_value={}),
            patch.object(wine_module.wine, "get_executable", return_value="/usr/bin/wine"),
            patch.object(wine_module, "open_wine_terminal") as open_wine_terminal,
        ):
            runner.run_wine_terminal()
        return open_wine_terminal.call_args.kwargs["working_dir"]

    def test_shell_starts_in_the_prefix(self):
        self.assertEqual(self.working_dir("/games/prefix", "/games/game"), "/games/prefix")

    def test_without_a_prefix_the_shell_starts_in_the_game_folder(self):
        self.assertEqual(self.working_dir(None, "/games/game"), "/games/game")

    def test_without_a_prefix_or_game_folder_the_shell_starts_at_home(self):
        self.assertEqual(self.working_dir(None, ""), os.path.expanduser("~"))


class TestProtonVulkanEnv(TestCase):
    def test_dxvk_environment_preserves_native_vulkan_detection(self):
        cases = (
            (["i386"], True, True, True),
            (["x86_64"], True, True, False),
            ([], False, True, False),
            ([], True, False, False),
            ([], True, True, True),
        )
        for missing, probe, dxvk, supported in cases:
            runner = wine_module.wine(wine_arch="win64")
            with (
                self.subTest(missing=missing, probe=probe, dxvk=dxvk),
                patch.object(wine_module.Runner, "get_env", return_value={}),
                patch.object(wine_module.wine, "runner_config", {"dxvk": dxvk}),
                patch.object(wine_module.wine, "get_executable", return_value="/usr/bin/umu-run"),
                patch.object(wine_module.wine, "read_version_from_config", return_value=wine_module.GE_PROTON_LATEST),
                patch.object(wine_module, "get_runner_files_dir_for_version", return_value=None),
                patch.object(wine_module.wine, "prefix_path", None),
                patch.object(wine_module.wine, "get_dll_managers", return_value=[]),
                patch.object(wine_module.wine, "get_dll_overrides", return_value={}),
                patch.object(wine_module.LINUX_SYSTEM, "arch", "x86_64"),
                patch.object(wine_module.LINUX_SYSTEM, "is_64_bit", True),
                patch.object(wine_module.LINUX_SYSTEM, "get_missing_lib_arch", return_value=missing),
                patch.object(wine_module.vkquery, "is_vulkan_supported", return_value=probe),
                patch.object(wine_module.vkquery, "get_vulkan_api_version", return_value=None),
                patch.object(wine_module.vkquery, "get_device_info", return_value=[]),
            ):
                env = runner.get_env()
                self.assertEqual(env.get("PROTON_USE_WINED3D"), None if supported else "1")
                self.assertEqual(env["PROTON_DXVK_D3D8"], "1" if supported else "0")
