import io
import os
import subprocess
import time
from unittest import TestCase

from gi.repository import GLib

from lutris.monitored_command import MonitoredCommand
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestGameProcessHasExited(TestCase):
    def start_process(self, *args):
        command = MonitoredCommand(["true"])
        command.game_process = subprocess.Popen(list(args))
        return command

    def test_running_process_has_not_exited(self):
        command = self.start_process("sleep", "30")
        try:
            self.assertFalse(command.game_process_has_exited)
        finally:
            command.game_process.kill()
            command.game_process.wait()

    def test_exited_process_is_left_to_be_reaped(self):
        command = self.start_process("sh", "-c", "exit 3")
        deadline = time.monotonic() + 10
        while not command.game_process_has_exited:
            self.assertLess(time.monotonic(), deadline, "the process was never reported as exited")
            time.sleep(0.01)
        # game_process_has_exited must not reap the process, or on_stop() could no longer collect its exit status
        self.assertEqual(command.game_process.wait(), 3)

    def test_command_that_never_started_has_exited(self):
        self.assertTrue(MonitoredCommand(["true"]).game_process_has_exited)


class TestStdoutWatch(TestCase):
    def setUp(self):
        self.command = MonitoredCommand(["test"])
        self.command.log_handlers = [self.command.log_handler_stdout]
        self.command.stdout_monitor = 1

    def test_nonblocking_pipe_without_data(self):
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb", buffering=0) as stdout, os.fdopen(write_fd, "wb", buffering=0) as writer:
            os.set_blocking(stdout.fileno(), False)
            self.assertTrue(self.command.on_stdout_output(stdout, GLib.IOCondition(GLib.IO_IN)))
            self.assertEqual(self.command.stdout, "")
            writer.write(b"output")
            self.assertTrue(self.command.on_stdout_output(stdout, GLib.IOCondition(GLib.IO_IN)))
            self.assertEqual(self.command.stdout, "output")

    def test_hangup_drains_remaining_output(self):
        stdout = io.BytesIO(b"last output")
        condition = GLib.IOCondition(GLib.IO_IN | GLib.IO_HUP)
        self.assertTrue(self.command.on_stdout_output(stdout, condition))
        self.assertEqual(self.command.stdout, "last output")
        self.assertFalse(self.command.on_stdout_output(stdout, GLib.IOCondition(GLib.IO_HUP)))
        self.assertIsNone(self.command.stdout_monitor)

    def test_eof_removes_watch(self):
        self.assertFalse(self.command.on_stdout_output(io.BytesIO(), GLib.IOCondition(GLib.IO_IN)))
        self.assertIsNone(self.command.stdout_monitor)

    def test_closed_stream_removes_watch(self):
        stdout = io.BytesIO()
        stdout.close()
        self.assertFalse(self.command.on_stdout_output(stdout, GLib.IOCondition(GLib.IO_IN)))
        self.assertIsNone(self.command.stdout_monitor)

    def test_stopped_command_removes_watch(self):
        self.command.is_running = False
        self.assertFalse(self.command.on_stdout_output(io.BytesIO(b"ignored"), GLib.IOCondition(GLib.IO_IN)))
        self.assertIsNone(self.command.stdout_monitor)
        self.assertEqual(self.command.stdout, "")
