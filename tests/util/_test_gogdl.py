import json
import os
import signal
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch

from lutris.util import gogdl
from lutris.util.gogdl import GogdlProgress


class TestGogdlOutcome(TestCase):
    def parse(self, *lines):
        progress = GogdlProgress()
        for line in lines:
            progress.parse_line(line)
        return progress

    def test_nothing_to_do(self):
        for line in ("[V2] INFO: All files look good", "[LINUX] INFO: All files look good", "[V1] INFO: Nothing to do"):
            with self.subTest(line=line):
                self.assertTrue(self.parse(line).nothing_to_do)

    def test_redist_nothing_to_do_is_not_the_game(self):
        self.assertFalse(self.parse("[REDIST] INFO: Nothing to do").nothing_to_do)

    def test_broken_files_counted(self):
        progress = self.parse("[V2] INFO: Found 3 broken files, repairing...")
        self.assertEqual(progress.broken_files, 3)
        self.assertFalse(progress.nothing_to_do)

    def test_plain_progress_has_no_outcome(self):
        progress = self.parse("[V2] INFO: Depot version: 2")
        self.assertFalse(progress.nothing_to_do)
        self.assertIsNone(progress.broken_files)


class TestStopGogdl(TestCase):
    """Cancelling an install must stop gogdl, and anything it started, rather than
    leave it downloading into a folder that is being removed."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.worker_pid_path = os.path.join(temp_dir.name, "worker.pid")
        # Stands in for gogdl: it starts a worker of its own, then waits for it
        self.fake_gogdl = os.path.join(temp_dir.name, "bin", "gogdl")
        os.makedirs(os.path.dirname(self.fake_gogdl))
        with open(self.fake_gogdl, "w", encoding="utf-8") as script:
            script.write('#!/bin/sh\nsleep 60 &\necho $! > "%s"\nwait\n' % self.worker_pid_path)
        os.chmod(self.fake_gogdl, 0o755)
        patcher = patch.object(gogdl.settings, "CACHE_DIR", temp_dir.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def worker_is_running(self):
        with open(self.worker_pid_path, encoding="utf-8") as pid_file:
            pid = int(pid_file.read())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        os.kill(pid, signal.SIGKILL)
        return True

    def test_stopping_gogdl_stops_its_workers(self):
        def on_started(stop):
            for _attempt in range(100):
                if os.path.exists(self.worker_pid_path) and os.path.getsize(self.worker_pid_path):
                    break
                time.sleep(0.05)
            stop()

        with (
            patch.object(gogdl, "_get_gogdl_binary", return_value=self.fake_gogdl),
            patch.object(gogdl, "_write_auth_config", return_value="/nonexistent/auth.json"),
            patch.object(gogdl, "_read_back_token"),
        ):
            with self.assertRaises(RuntimeError):
                gogdl.run_gogdl("download", "1207658924", "/nonexistent/games", on_started=on_started)
        time.sleep(0.2)
        self.assertFalse(self.worker_is_running())


class TestGogdlCrash(TestCase):
    """When gogdl itself crashes, the error must say why, not only that it did."""

    # The stderr of the real PyInstaller build on a bad auth file
    CRASH = (
        "Traceback (most recent call last):\n"
        '  File "cli.py", line 40, in main\n'
        '  File "gogdl/auth.py", line 31, in __read_config\n'
        "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n"
    )
    PYI_ERROR = "[PYI-929933:ERROR] Failed to execute script 'cli' due to unhandled exception!\n"

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.fake_gogdl = os.path.join(temp_dir.name, "bin", "gogdl")
        os.makedirs(os.path.dirname(self.fake_gogdl))
        patcher = patch.object(gogdl.settings, "CACHE_DIR", temp_dir.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_failing_gogdl(self, stderr):
        with open(self.fake_gogdl, "w", encoding="utf-8") as script:
            script.write("#!/bin/sh\ncat >&2 <<'END'\n%sEND\nexit 1\n" % stderr)
        os.chmod(self.fake_gogdl, 0o755)
        with (
            patch.object(gogdl, "_get_gogdl_binary", return_value=self.fake_gogdl),
            patch.object(gogdl, "_write_auth_config", return_value="/nonexistent/auth.json"),
            patch.object(gogdl, "_read_back_token"),
        ):
            with self.assertRaises(RuntimeError) as error:
                gogdl.run_gogdl("download", "1207658924", "/nonexistent/games")
        return str(error.exception)

    def test_crash_reports_the_exception(self):
        with self.assertLogs(gogdl.logger, "ERROR") as logs:
            message = self.run_failing_gogdl(self.CRASH + self.PYI_ERROR)
        self.assertIn("gogdl crashed:\n" + self.CRASH.rstrip(), logs.output[0])
        self.assertEqual(
            message,
            "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n" + self.PYI_ERROR.rstrip(),
        )

    def test_chained_crash_logs_both_tracebacks(self):
        cause = "Traceback (most recent call last):\n  File \"gogdl/api.py\", line 12, in get\nKeyError: 'token'\n"
        during = "\nDuring handling of the above exception, another exception occurred:\n\n"
        with self.assertLogs(gogdl.logger, "ERROR") as logs:
            message = self.run_failing_gogdl(cause + during + self.CRASH + self.PYI_ERROR)
        self.assertIn("gogdl crashed:\n" + cause + self.CRASH.rstrip(), logs.output[0])
        self.assertTrue(message.startswith("KeyError: 'token'\njson.decoder.JSONDecodeError"))

    def test_output_after_a_traceback_is_not_collected(self):
        message = self.run_failing_gogdl(self.CRASH + "[V2] INFO: Deleted: 0 New: 1744 Changed: 0\n")
        self.assertEqual(message, "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)")

    def test_log_line_inside_a_traceback_is_not_the_exception(self):
        records = (
            "[PROGRESS] INFO: = Progress: 12.50 1024/8192, Running for: 00:00:03, ETA: 00:00:21\n"
            "[V2] ERROR: Failed to fetch chunk\n"
        )
        frames = self.CRASH.splitlines(keepends=True)
        with self.assertLogs(gogdl.logger, "ERROR") as logs:
            message = self.run_failing_gogdl("".join(frames[:2]) + records + "".join(frames[2:]))
        self.assertIn("gogdl crashed:\n" + self.CRASH.rstrip(), logs.output[0])
        self.assertEqual(
            message,
            "[V2] ERROR: Failed to fetch chunk\n"
            "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
        )


class TestSetupCommands(TestCase):
    """The setup program depends on the age of the build, as the manifest describes"""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.game_path = temp_dir.name
        self.manifest_path = os.path.join(self.game_path, "manifest")
        for target, value in (("_find_manifest", self.manifest_path), ("_download_script_interpreter", "/isi.exe")):
            patcher = patch.object(gogdl, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for product_id in ("1", "2"):
            self.write("goggame-%s.info" % product_id, json.dumps({"language": "German", "buildId": "7"}))

    def write(self, path, text=""):
        path = os.path.join(self.game_path, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
        return path

    def get_commands(self, manifest, product_ids):
        self.write("manifest", json.dumps(manifest))
        return gogdl.get_setup_commands("1", self.game_path, product_ids)

    def test_script_interpreter_runs_for_each_installed_product(self):
        products = [{"productId": i, "temp_executable": ""} for i in ("1", "2", "3")]
        manifest = {"version": 2, "scriptInterpreter": True, "products": products}
        commands = self.get_commands(manifest, {"1", "2", "3"})
        self.assertEqual([path for path, _args in commands], ["/isi.exe", "/isi.exe"])
        arguments = commands[1][1]
        windows_path = "Z:" + self.game_path.replace("/", "\\")
        for argument in (
            "/ProductId=2",
            "/Language=German",
            "/DIR=" + windows_path,
            "/supportDir=" + windows_path + "\\gog-support",
        ):
            self.assertIn(argument, arguments)
        self.assertEqual(len(self.get_commands(manifest, {"2"})), 1)

    def test_product_executable(self):
        manifest = {"version": 2, "products": [{"productId": "1", "temp_executable": "setup.exe"}]}
        self.assertEqual(self.get_commands(manifest, {"1"}), [])  # not downloaded
        path = self.write("gog-support/1/setup.exe")
        self.assertEqual([p for p, _args in self.get_commands(manifest, {"1"})], [path])

    def test_v1_support_command(self):
        path = self.write("gog-support/1/setup.exe")
        manifest = {"version": 1, "product": {"support_commands": [{"gameID": "1", "executable": "/setup.exe"}]}}
        self.assertEqual([p for p, _args in self.get_commands(manifest, {"1"})], [path])
