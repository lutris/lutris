import json
import os
import sys
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

import yaml

from lutris.installer.commands import get_scummvm_game_config, normalize_accepted_return_code
from lutris.installer.errors import ScriptingError
from lutris.installer.interpreter import ScriptInterpreter
from lutris.util.strings import split_arguments
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestExecuteCommand(TestCase):
    def setUp(self):
        installer = {
            "script": {"game": {"exe": "test"}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "linux",
        }
        self.interpreter = ScriptInterpreter(installer)
        process_patch = patch("lutris.installer.commands.MonitoredCommand")
        self.process = process_patch.start()
        self.addCleanup(process_patch.stop)
        schedule_patch = patch("lutris.installer.commands.schedule_repeating_at_idle")
        self.schedule = schedule_patch.start()
        self.addCleanup(schedule_patch.stop)

    def assert_invalid_command(self, params):
        step = {"execute": params}
        command_name, command, command_data = self.interpreter._map_command(step)
        self.assertEqual(command_name, "execute")
        with self.assertRaisesRegex(ScriptingError, "command.*string") as error:
            command(command_data)
        self.assertIs(error.exception.faulty_data, params)
        self.process.assert_not_called()
        self.schedule.assert_not_called()

    def test_nested_list_from_yaml_reports_a_scripting_error(self):
        step = yaml.safe_load("execute:\n  command:\n  - - 'pwd'\n")
        self.assert_invalid_command(step["execute"])

    def test_non_string_commands_report_scripting_errors(self):
        for value in ([], {}, None, False, True, 0, 1, 1.5):
            with self.subTest(command=value):
                self.assert_invalid_command({"command": value})

    def test_invalid_command_is_rejected_before_parsing_other_parameters(self):
        params = {"command": [["pwd"]], "args": "'", "return_code": "7"}
        self.assert_invalid_command(params)
        self.assertEqual(params["return_code"], "7")

    def test_string_command_keeps_shell_parsing_and_monitoring(self):
        result = self.interpreter.execute({"command": "  echo Hello World! | cat  ", "disable_runtime": True})

        self.assertEqual(result, "STOP")
        self.assertEqual(self.process.call_args.args[0][1:], ["-c", "echo Hello World! | cat"])
        self.assertEqual(self.process.call_args.kwargs["include_processes"], ["bash"])
        self.assertEqual(self.process.return_value.accepted_return_code, "0")
        self.process.return_value.start.assert_called_once_with()
        self.schedule.assert_called_once_with(
            self.interpreter._monitor_task, self.process.return_value, interval_seconds=1.0
        )

    def test_file_command_keeps_arguments_and_return_code(self):
        params = {
            "file": sys.executable,
            "args": '-c "print(123)"',
            "return_code": "7",
            "disable_runtime": True,
        }
        result = self.interpreter.execute(params)

        self.assertEqual(result, "STOP")
        self.assertEqual(self.process.call_args.args[0], [sys.executable, "-c", "print(123)"])
        self.assertEqual(self.process.call_args.kwargs["include_processes"], [])
        self.assertEqual(self.process.return_value.accepted_return_code, "7")
        self.process.return_value.start.assert_called_once_with()

    def test_runtime_env_honours_prefer_system_libs(self):
        for configured, expected in (({}, True), ({"prefer_system_libs": False}, False)):
            with self.subTest(configured=configured):
                with (
                    patch("lutris.installer.commands.LutrisConfig") as config,
                    patch("lutris.installer.commands.runtime.get_env", return_value={}) as get_env,
                ):
                    config.return_value.system_config = configured
                    self.interpreter.execute({"command": "true"})
                config.assert_called_once_with(runner_slug="linux")
                get_env.assert_called_once_with(prefer_system_libs=expected)

    def test_file_and_command_remain_mutually_exclusive(self):
        with self.assertRaisesRegex(ScriptingError, "file and command can't be used at the same time"):
            self.interpreter.execute({"file": sys.executable, "command": "echo test"})
        self.process.assert_not_called()


class TestWineTask(TestCase):
    def test_eject_disc_accepts_injected_wine_arguments(self):
        """task() gives every wine task wine_path, prefix and arch; eject_disc must accept them."""
        installer = {
            "script": {"game": {"arch": "win32"}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "wine",
        }
        interpreter = ScriptInterpreter(installer)
        with (
            patch.object(ScriptInterpreter, "get_wine_path", return_value="/usr/bin/wine"),
            patch("lutris.runners.commands.wine.wineexec") as wineexec,
        ):
            interpreter.task({"name": "eject_disc"})
        wineexec.assert_called_once()
        self.assertEqual(wineexec.call_args.kwargs["arch"], "win32")

    def test_task_env_merges_over_script_env(self):
        """Every wine task gets system/env from the script, with the task's 'env' overriding it."""
        installer = {
            "script": {"game": {"arch": "win64"}, "system": {"env": {"SHARED": "script", "SCRIPT_ONLY": "$GAMEDIR"}}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "wine",
        }
        interpreter = ScriptInterpreter(installer)
        for task_name in ("wineexec", "winecfg", "set_regedit"):
            with (
                self.subTest(task=task_name),
                patch.object(ScriptInterpreter, "get_wine_path", return_value="/usr/bin/wine"),
                patch.object(interpreter, "_substitute", side_effect=lambda value: value.replace("$GAMEDIR", "/g")),
                patch("lutris.installer.commands.import_task") as import_task,
            ):
                interpreter.task({"name": task_name, "env": {"SHARED": "task", "TASK_ONLY": "$GAMEDIR"}})
                self.assertEqual(
                    import_task.return_value.call_args.kwargs["env"],
                    {"SHARED": "task", "SCRIPT_ONLY": "/g", "TASK_ONLY": "/g"},
                )

    def test_detects_architecture_after_prefix_substitution(self):
        installer = {
            "script": {"game": {}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "wine",
        }
        interpreter = ScriptInterpreter(installer)
        with tempfile.TemporaryDirectory() as prefix:
            with open(os.path.join(prefix, "system.reg"), "w", encoding="utf-8") as registry:
                registry.write("WINE REGISTRY Version 2\n#arch=win32\n")

            for params, expected in (({}, "win32"), ({"arch": "auto"}, "win32"), ({"arch": "win64"}, "win64")):
                with (
                    self.subTest(params=params),
                    patch.object(ScriptInterpreter, "get_wine_path", return_value="/usr/bin/wine"),
                    patch.object(
                        interpreter, "_substitute", side_effect=lambda value: value.replace("$GAMEDIR", prefix)
                    ),
                    patch("lutris.runners.commands.wine.wineexec") as wineexec,
                ):
                    interpreter.task({"name": "eject_disc", **params})
                    self.assertEqual(wineexec.call_args.kwargs["prefix"], prefix)
                    self.assertEqual(wineexec.call_args.kwargs["arch"], expected)


class TestMonitorTaskReturnCode(TestCase):
    def setUp(self):
        installer = {
            "script": {"game": {"exe": "test"}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "linux",
        }
        self.interpreter = ScriptInterpreter(installer)
        iter_patch = patch.object(self.interpreter, "_iter_commands")
        self.iter_commands = iter_patch.start()
        self.addCleanup(iter_patch.stop)

    def monitor(self, return_code, accepted_return_code):
        command = Mock(is_running=False, return_code=return_code, accepted_return_code=accepted_return_code)
        return self.interpreter._monitor_task(command)

    def test_accepts_plain_return_code(self):
        self.assertFalse(self.monitor("1", 1))
        self.iter_commands.assert_called_once_with()

    def test_accepts_legacy_raw_status(self):
        # Scripts on lutris.net use these values, as int or str; each is an exit code * 256
        for legacy, exit_code in ((256, "1"), ("50944", "199"), (65280, "255")):
            with self.subTest(legacy=legacy):
                self.assertFalse(self.monitor(exit_code, legacy))

    def test_always_accepts_zero(self):
        self.assertFalse(self.monitor("0", "7"))

    def test_rejects_other_return_codes(self):
        for return_code, accepted in (("2", 1), ("256", 256), ("-9", "0"), ("", "0")):
            with self.subTest(return_code=return_code, accepted=accepted):
                with self.assertRaisesRegex(ScriptingError, "Command exited with code"):
                    self.monitor(return_code, accepted)
        self.iter_commands.assert_not_called()


class TestNormalizeAcceptedReturnCode(TestCase):
    def test_normalizes(self):
        cases = [(0, "0"), ("0", "0"), (1, "1"), (255, "255"), (256, "1"), ("768", "3"), (65280, "255"), (-9, "-9")]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(normalize_accepted_return_code(value), expected)

    def test_leaves_non_numbers_alone(self):
        self.assertEqual(normalize_accepted_return_code("abc"), "abc")
        self.assertEqual(normalize_accepted_return_code(None), "None")


class TestGogdlSetupPath(TestCase):
    """gogdl appends installDirectory to --path for downloads only; update and
    repair write into --path as given, so they must get the game directory."""

    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.game_dir = os.path.join(self.tmp.name, "Some Game")
        os.makedirs(self.game_dir)
        os.makedirs(os.path.join(self.tmp.name, "pfx"))
        open(os.path.join(self.game_dir, "goggame-1.info"), "w", encoding="utf-8").close()
        installer = {
            "script": {"game": {"exe": "test"}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "wine",
        }
        self.interpreter = ScriptInterpreter(installer)
        self.interpreter.target_path = self.tmp.name
        self.interpreter.interpreter_ui_delegate = Mock()
        run_patch = patch("lutris.installer.commands.run_gogdl")
        self.run_gogdl = run_patch.start()
        self.addCleanup(run_patch.stop)
        post_patch = patch.object(ScriptInterpreter, "_apply_gogdl_post_install")
        self.post_install = post_patch.start()
        self.addCleanup(post_patch.stop)
        setup_patch = patch(
            "lutris.installer.commands.get_setup_commands", return_value=[("setup.exe", ["/DIR=Z:\\a b"])]
        )
        self.get_setup_commands = setup_patch.start()
        self.addCleanup(setup_patch.stop)
        task_patch = patch.object(ScriptInterpreter, "task")
        self.task = task_patch.start()
        self.addCleanup(task_patch.stop)

    def test_download_runs_game_setup(self):
        self.interpreter.gogdl_setup({"game_id": "1"})
        self.get_setup_commands.assert_called_once_with("1", self.game_dir, {"1"})
        task = self.task.call_args.args[0]
        self.assertEqual(task["executable"], "setup.exe")
        self.assertEqual(split_arguments(task["args"]), ["/DIR=Z:\\a b"])

    def test_dlc_download_sets_up_only_the_dlc(self):
        self.interpreter.gogdl_setup({"game_id": "1", "dlcs": "2", "preserve_manifest": True})
        self.get_setup_commands.assert_called_once_with("1", self.game_dir, {"2"})

    def test_update_and_repair_do_not_repeat_setup(self):
        for command in ("update", "repair"):
            self.interpreter.gogdl_setup({"game_id": "1", "command": command})
        self.get_setup_commands.assert_not_called()

    def test_setup_comes_before_the_configuration(self):
        # GOG's setup can put the game's executable in place
        self.task.side_effect = lambda _task: self.post_install.assert_not_called()
        self.interpreter.gogdl_setup({"game_id": "1"})
        self.task.assert_called_once()
        self.post_install.assert_called_once()

    def test_without_wine_only_the_support_files_are_copied(self):
        self.interpreter.installer.runner = "dosbox"
        support_path = os.path.join(self.game_dir, "gog-support", "1", "app", "DOSBOX")
        os.makedirs(support_path)
        open(os.path.join(support_path, "dosbox.exe"), "w", encoding="utf-8").close()
        self.post_install.side_effect = lambda game_path, _platform: self.assertTrue(
            os.path.isfile(os.path.join(game_path, "DOSBOX", "dosbox.exe"))
        )
        self.interpreter.gogdl_setup({"game_id": "1"})
        self.get_setup_commands.assert_not_called()
        self.post_install.assert_called_once()

    def test_setup_failure_does_not_fail_the_install(self):
        self.get_setup_commands.side_effect = RuntimeError("no interpreter")
        self.interpreter.gogdl_setup({"game_id": "1"})
        self.task.assert_not_called()

    def test_download_targets_parent_directory(self):
        self.interpreter.gogdl_setup({"game_id": "1", "command": "download"})
        self.assertEqual(self.run_gogdl.call_args.kwargs["path"], self.tmp.name)
        self.post_install.assert_called_once_with(self.game_dir, "windows")

    def test_update_and_repair_target_game_directory(self):
        for command in ("update", "repair"):
            with self.subTest(command=command):
                self.interpreter.gogdl_setup({"game_id": "1", "command": command})
                self.assertEqual(self.run_gogdl.call_args.kwargs["path"], self.game_dir)
                self.post_install.assert_called_with(self.game_dir, "windows")

    def run_repair_or_update(self, command, nothing_to_do=False, broken_files=None):
        outcome = self.run_gogdl.return_value
        outcome.nothing_to_do = nothing_to_do
        outcome.broken_files = broken_files
        self.interpreter.gogdl_setup({"game_id": "1", "command": command})
        return self.interpreter.install_complete_text

    def test_completion_text_reports_outcome(self):
        self.assertIn("nothing needed repairing", self.run_repair_or_update("repair", nothing_to_do=True))
        self.assertIn("repaired: 3", self.run_repair_or_update("repair", broken_files=3))
        self.assertIn("were repaired", self.run_repair_or_update("repair"))
        self.assertIn("already up to date", self.run_repair_or_update("update", nothing_to_do=True))

    def test_completion_text_left_alone_after_real_update(self):
        self.assertIsNone(self.run_repair_or_update("update"))


class TestCheckPathWithinTarget(TestCase):
    def setUp(self):
        installer = {
            "script": {"game": {"exe": "test"}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "linux",
        }
        self.delegate = Mock()
        self.delegate.service = None
        self.delegate.appid = None
        self.interpreter = ScriptInterpreter(installer, self.delegate)
        self.interpreter.target_path = "/games/test"
        steam_patch = patch("lutris.installer.interpreter.steam")
        steam_patch.start().steam.return_value.steam_data_dir = "/steam"
        self.addCleanup(steam_patch.stop)

    def check(self, path, **kwargs):
        self.interpreter._check_path_within_target(path, "test", **kwargs)

    def test_trusted_directories_do_not_prompt(self):
        for path in (
            "/games/test",
            "/games/test/data/file.txt",
            os.path.join(self.interpreter.cache_path, "patch"),
            "/steam/steamapps/common/Game/steam_appid.txt",
        ):
            with self.subTest(path=path):
                self.check(path)
        self.delegate.prompt_for_external_path.assert_not_called()

    def test_parent_reference_out_of_game_directory_prompts(self):
        self.delegate.prompt_for_external_path.return_value = True
        self.check("/games/test/../steam/drive_c/file.dll")
        self.delegate.prompt_for_external_path.assert_called_once_with(
            "test", "/games/test/../steam/drive_c/file.dll", "/games/test"
        )

    def test_denied_path_raises(self):
        self.delegate.prompt_for_external_path.return_value = False
        with self.assertRaises(ScriptingError):
            self.check("/home/user/.config/game/settings.ini")

    def test_without_target_path_nothing_is_checked(self):
        self.interpreter.target_path = None
        self.check("/anywhere/at/all")
        self.delegate.prompt_for_external_path.assert_not_called()

    def test_allowed_file_allows_its_siblings(self):
        self.delegate.prompt_for_external_path.return_value = True
        self.check("/home/user/.config/game/settings.ini")
        self.check("/home/user/.config/game/other.ini")
        self.assertEqual(self.delegate.prompt_for_external_path.call_count, 1)

    def test_allowed_directory_does_not_allow_its_siblings(self):
        self.delegate.prompt_for_external_path.return_value = True
        self.check("/home/user/.local/share/game", is_directory=True)
        self.check("/home/user/.local/share/game/saves/1.sav")
        self.assertEqual(self.delegate.prompt_for_external_path.call_count, 1)
        self.check("/home/user/.local/share/other-game", is_directory=True)
        self.assertEqual(self.delegate.prompt_for_external_path.call_count, 2)


class TestScummvmGameConfig(TestCase):
    """GOG ScummVM games are run with the ScummVM runner, using GOG's configuration."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.install_path = os.path.join(self.tmp.name, "Some Game")

    def get_config(self, arguments):
        gog_config = {
            "playTasks": [
                {"category": "document", "path": "Manual.pdf"},
                {"category": "game", "path": "ScummVM\\scummvm.exe", "arguments": arguments},
            ]
        }
        return get_scummvm_game_config(gog_config, self.install_path)

    def test_gog_configuration_is_left_out(self):
        game_config = self.get_config('--fullscreen -c "..\\atlantis.ini" atlantis')
        self.assertEqual(game_config["game_id"], "atlantis")
        self.assertEqual(game_config["path"], self.install_path)
        self.assertEqual(split_arguments(game_config["args"]), ["--fullscreen"])

    def test_other_arguments_are_kept(self):
        game_config = self.get_config("--subtitles sq5")
        self.assertEqual(game_config["game_id"], "sq5")
        self.assertEqual(split_arguments(game_config["args"]), ["--subtitles"])

    def test_no_game_task_gives_no_configuration(self):
        self.assertIsNone(get_scummvm_game_config({"playTasks": []}, self.install_path))


class TestFinishInstallEntryPoint(TestCase):
    """The installer warns when the game's entry point is missing, but some are directories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        installer = {
            "script": {"game": {}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "scummvm",
        }
        self.interpreter = ScriptInterpreter(installer)
        self.interpreter.target_path = self.tmp.name
        self.interpreter.interpreter_ui_delegate = Mock()
        for mock_patch in (
            patch("lutris.installer.interpreter.AsyncCall"),
            patch.object(ScriptInterpreter, "_update_cache_locks_state"),
        ):
            mock_patch.start()
            self.addCleanup(mock_patch.stop)

    def finish(self, game_config):
        with patch.object(self.interpreter.installer, "save", return_value=(1, {"game": game_config})):
            self.interpreter._finish_install()
        return self.interpreter.interpreter_ui_delegate.report_finished.call_args.args[1]

    def test_directory_entry_point_is_found(self):
        self.assertNotIn("can't be found", self.finish({"game_id": "sq5", "path": self.tmp.name}))

    def test_missing_entry_point_is_reported(self):
        missing_path = os.path.join(self.tmp.name, "missing")
        self.assertIn("can't be found", self.finish({"game_id": "sq5", "path": missing_path}))


LAUNCHER_TASK = {"category": "game", "isPrimary": True, "path": "Launcher.exe", "type": "FileTask"}
SCUMMVM_TASK = {
    "category": "game",
    "path": "ScummVM\\scummvm.exe",
    "arguments": '-c "..\\atlantis.ini" atlantis',
    "workingDir": "ScummVM",
    "type": "FileTask",
}


class TestScummvmFromDepot(TestCase):
    """Only the ScummVM installer of a GOG game turns it into a ScummVM game."""

    def install(self, runner, play_tasks):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "goggame-1.info"), "w", encoding="utf-8") as info_file:
            json.dump({"playTasks": play_tasks}, info_file)
        installer = {
            "script": {"game": {}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": runner,
        }
        interpreter = ScriptInterpreter(installer)
        interpreter._apply_gogdl_post_install(tmp.name, "windows")
        return interpreter.installer, tmp.name

    def test_scummvm_installer_uses_the_scummvm_task(self):
        installer, install_path = self.install("scummvm", [LAUNCHER_TASK, SCUMMVM_TASK])
        self.assertEqual(installer.runner, "scummvm")
        self.assertEqual(installer.script["game"], {"game_id": "atlantis", "path": install_path, "args": ""})

    def test_wine_installer_stays_wine(self):
        installer, _install_path = self.install("wine", [SCUMMVM_TASK])
        self.assertEqual(installer.runner, "wine")
        self.assertNotIn("game_id", installer.script["game"])

    def test_scummvm_installer_needs_a_scummvm_task(self):
        with self.assertRaises(ScriptingError):
            self.install("scummvm", [LAUNCHER_TASK])


DOSBOX_TASK = {
    "category": "game",
    "isPrimary": True,
    "path": "DOSBOX\\dosbox.exe",
    "arguments": '-conf "..\\dosboxTH.conf" -conf "..\\dosboxTH_single.conf" -noconsole -c "exit"',
    "workingDir": "DOSBOX",
    "type": "FileTask",
}


class TestDosboxFromDepot(TestCase):
    """Only the DOSBox installer of a GOG game turns it into a DOSBox game."""

    def install(self, runner, play_tasks, conf_files=("dosboxTH.conf", "dosboxTH_single.conf")):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "goggame-1.info"), "w", encoding="utf-8") as info_file:
            json.dump({"playTasks": play_tasks}, info_file)
        os.makedirs(os.path.join(tmp.name, "DOSBOX"))
        for conf_file in (os.path.join("DOSBOX", "dosbox.exe"),) + conf_files:
            with open(os.path.join(tmp.name, conf_file), "w", encoding="utf-8"):
                pass
        installer = {
            "script": {"game": {}},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": runner,
        }
        interpreter = ScriptInterpreter(installer)
        interpreter._apply_gogdl_post_install(tmp.name, "windows")
        return interpreter.installer, tmp.name

    def test_dosbox_installer_uses_the_dosbox_task(self):
        launcher_task = dict(LAUNCHER_TASK, isPrimary=False)
        installer, install_path = self.install("dosbox", [launcher_task, DOSBOX_TASK])
        self.assertEqual(installer.runner, "dosbox")
        self.assertEqual(
            installer.script["game"],
            {
                "main_file": os.path.join(install_path, "dosboxTH_single.conf"),
                "config_file": os.path.join(install_path, "dosboxTH.conf"),
                "working_dir": os.path.join(install_path, "DOSBOX"),
            },
        )

    def test_wine_installer_stays_wine(self):
        installer, install_path = self.install("wine", [DOSBOX_TASK])
        self.assertEqual(installer.runner, "wine")
        self.assertNotIn("main_file", installer.script["game"])
        self.assertEqual(installer.script["game"]["exe"], os.path.join(install_path, "DOSBOX", "dosbox.exe"))

    def test_dosbox_installer_needs_a_dosbox_task(self):
        with self.assertRaises(ScriptingError):
            self.install("dosbox", [LAUNCHER_TASK])

    def test_dosbox_installer_needs_the_configuration(self):
        with self.assertRaises(ScriptingError):
            self.install("dosbox", [DOSBOX_TASK], conf_files=())
