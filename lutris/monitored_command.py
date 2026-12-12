"""Threading module, used to launch games while monitoring them."""

import contextlib
import fcntl
import io
import os
import shlex
import subprocess
import sys
import uuid
from collections.abc import Callable
from copy import copy
from typing import IO, TYPE_CHECKING

from gi.repository import GLib

from lutris import settings
from lutris.util import system
from lutris.util.log import logger
from lutris.util.shell import get_terminal_script

if TYPE_CHECKING:
    from gi.repository import Gtk

    from lutris.runners.runner import Runner


def get_wrapper_script_location() -> str:
    """Return absolute path of lutris-wrapper script"""
    wrapper_relpath = "share/lutris/bin/lutris-wrapper"
    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "..")),
        os.path.dirname(os.path.dirname(settings.__file__)),
        "/usr",
        "/usr/local",
    ]
    for candidate in candidates:
        wrapper_abspath = os.path.join(candidate, wrapper_relpath)
        if os.path.isfile(wrapper_abspath):
            return wrapper_abspath
    raise FileNotFoundError("Couldn't find lutris-wrapper script in any of the expected locations")


WRAPPER_SCRIPT = get_wrapper_script_location()
RUNNING_COMMANDS = set()


class MonitoredCommand:
    """Exexcutes a commmand while keeping track of its state"""

    fallback_cwd = "/tmp"

    def __init__(
        self,
        command: list[str],
        runner: "Runner | None" = None,
        env: dict[str, str] | None = None,
        term: str | None = None,
        cwd: str | None = None,
        include_processes: list[str] | None = None,
        exclude_processes: list[str] | None = None,
        log_buffer: "Gtk.TextBuffer | None" = None,
        title: str | None = None,
    ):  # pylint: disable=too-many-arguments
        self.ready_state = True
        self.env = self.get_environment(env)

        self.accepted_return_code = "0"

        self.command = command
        self.runner = runner
        self.stop_func: Callable[[], bool] = lambda: True
        self.game_process: subprocess.Popen[bytes] | None = None
        self.prevent_on_stop = False
        self.return_code = None
        self.terminal = term
        self.is_running = True
        self.error = None
        self.log_handlers = [
            self.log_handler_stdout,
            self.log_handler_console_output,
        ]
        self.set_log_buffer(log_buffer)
        self.stdout_monitor = None
        self.include_processes = include_processes or []
        self.exclude_processes = exclude_processes or []

        self.cwd = self.get_cwd(cwd)

        self._stdout = io.StringIO()

        self._title = title if title else command[0]

    @property
    def stdout(self) -> str:
        return self._stdout.getvalue()

    @property
    def game_process_has_exited(self) -> bool:
        """True once the process has exited. Unlike 'is_running', this does not wait for the
        GLib main loop to notice, so it is accurate even in code that blocks the main loop.
        The process is left unreaped, for on_stop() to collect as usual."""
        if not self.game_process or self.game_process.returncode is not None:
            return True
        try:
            return os.waitid(os.P_PID, self.game_process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            return True  # already reaped

    def get_wrapper_command(self) -> list[str]:
        """Return launch arguments for the wrapper script"""
        # Invoke the wrapper via the current Python explicitly rather than
        # relying on its `#!/usr/bin/env python3` shebang. The shebang
        # resolves through PATH at exec time, which silently picks up a
        # different interpreter in distribution scenarios where the host
        # Python doesn't match the one running Lutris (AppImage, venv
        # launched from outside, etc.) — and a wrong-version Python
        # crashes hard on Lutris's own stdlib via the inherited
        # PYTHONPATH.
        wrapper_command = (
            [
                sys.executable,
                WRAPPER_SCRIPT,
                self._title,
                str(len(self.include_processes)),
                str(len(self.exclude_processes)),
            ]
            + self.include_processes
            + self.exclude_processes
        )
        if not self.terminal:
            return wrapper_command + list(self.command)

        terminal_path = system.find_required_executable(self.terminal)
        script_path = get_terminal_script(self.command, self.cwd, self.env)
        return wrapper_command + [terminal_path, "-e", script_path]

    def set_log_buffer(self, log_buffer: "Gtk.TextBuffer | None") -> None:
        """Attach a TextBuffer to this command enables the buffer handler"""
        if not log_buffer:
            return None
        self.log_buffer = log_buffer
        if self.log_handler_buffer not in self.log_handlers:
            self.log_handlers.append(self.log_handler_buffer)

    def get_cwd(self, cwd: str | None) -> str:
        """Return the current working dir of the game"""
        if not cwd:
            cwd = self.runner.working_dir if self.runner else None
        return os.path.expanduser(cwd or "~")

    @staticmethod
    def get_environment(user_env: dict[str, str] | None) -> dict[str, str]:
        """Process the user provided environment variables for use as self.env"""
        env = copy(user_env) if user_env else {}

        # Defense-in-depth for lutris-wrapper subprocesses: the wrapper script
        # bootstraps its own sys.path when run from a git checkout, but
        # publishing PYTHONPATH here means any unusual layout the wrapper's
        # own bootstrap doesn't recognise still resolves `from lutris...`
        # imports. Safe because:
        #   * The wrapper now runs on the same Python as Lutris (sys.executable
        #     in get_wrapper_command), so an inherited PYTHONPATH pointing at
        #     our stdlib is ABI-compatible.
        #   * lutris-wrapper deletes PYTHONPATH from os.environ before
        #     spawning the game, so the leak doesn't propagate to Wine,
        #     umu-launcher, or any other runner subprocess.
        env["PYTHONPATH"] = ":".join(sys.path)
        # Drop bad values of environment keys, those will confuse the Python
        # interpreter.
        game_uuid = str(uuid.uuid4())
        env["LUTRIS_GAME_UUID"] = game_uuid
        env["LUTRIS_RETURN_CODE_FILE"] = os.path.join(settings.TMP_DIR, "return-code-%s" % game_uuid)

        cleaned = {}
        for key, value in env.items():
            if "=" in key:
                logger.warning("Environment variable name '%s' contains '=' so it can't be used; skipping.", key)
            elif value is None:
                logger.warning("Environment variable '%s' has None for its value; skipping.", key)
            elif not isinstance(value, str):
                logger.warning("Environment variable '%s' value '%s' is not a string; converting.", key, value)
                cleaned[key] = str(value)
            else:
                cleaned[key] = value
        return cleaned

    def get_child_environment(self) -> dict[str, str]:
        """Returns the calculated environment for the child process."""
        env = system.get_environment()
        env.update(self.env)
        return env

    def start(self) -> None:
        """Run the thread."""
        if os.environ.get("LUTRIS_DEBUG_ENV") == "1":
            for key, value in self.env.items():
                logger.debug('%s="%s"', key, value)
        wrapper_command = self.get_wrapper_command()
        env = self.get_child_environment()

        self.game_process = self.execute_process(wrapper_command, env)
        RUNNING_COMMANDS.add(self)

        if not self.game_process:
            logger.error("No game process available")
            return None

        GLib.child_watch_add(self.game_process.pid, self.on_stop)  # type: ignore

        stdout = self.game_process.stdout
        if stdout is None:
            return

        # Keep ownership and reading of the pipe with subprocess.Popen.
        fileno = stdout.fileno()
        fcntl.fcntl(fileno, fcntl.F_SETFL, fcntl.fcntl(fileno, fcntl.F_GETFL) | os.O_NONBLOCK)
        channel = GLib.IOChannel.unix_new(fileno)
        channel.set_close_on_unref(False)

        def on_output(_channel: GLib.IOChannel, condition: GLib.IOCondition) -> bool:
            return self.on_stdout_output(stdout, condition)

        self.stdout_monitor = GLib.io_add_watch(
            channel,
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition(GLib.IO_IN | GLib.IO_HUP),
            on_output,
        )

    def log_filter(self, line: str) -> bool:
        """Filter out some message we don't want to show to the user."""
        if "GStreamer-WARNING **" in line:
            return False
        if "Bad file descriptor" in line:
            return False
        if "'libgamemodeauto.so.0' from LD_PRELOAD" in line:
            return False
        if "Unable to read VR Path Registry" in line:
            return False
        return True

    def log_handler_stdout(self, line: str) -> None:
        """Add the line to this command's stdout attribute"""
        if not self.log_filter(line):
            return None
        self._stdout.write(line)

    def log_handler_buffer(self, line: str) -> None:
        """Add the line to the associated LogBuffer object"""
        self.log_buffer.insert(self.log_buffer.get_end_iter(), line, -1)

    def log_handler_console_output(self, line: str) -> None:
        """Print the line to stdout"""
        if not self.log_filter(line):
            return None
        with contextlib.suppress(BlockingIOError):
            sys.stdout.write(line)
            sys.stdout.flush()

    def get_return_code(self) -> str:
        """Get the return code from the file written by the wrapper"""
        return_code_path = self.env["LUTRIS_RETURN_CODE_FILE"]
        if os.path.exists(return_code_path):
            with open(return_code_path, encoding="utf-8") as return_code_file:
                return_code = return_code_file.read()
            os.unlink(return_code_path)
        else:
            return_code = ""
            logger.warning("No file %s", return_code_path)
        return return_code

    def on_stop(self, pid: GLib.Pid, _user_data: None) -> bool:
        """Callback registered on game process termination"""
        if self.prevent_on_stop:  # stop() already in progress
            return False
        if self.game_process:
            self.game_process.wait()
        self.return_code = self.get_return_code()
        self.is_running = False
        logger.debug("Process %s has terminated with code %s", pid, self.return_code)
        resume_stop = self.stop()
        if not resume_stop:
            logger.info("Full shutdown prevented")
            return False
        return False

    def on_stdout_output(self, stdout: IO[bytes], condition: GLib.IOCondition) -> bool:
        """Called by the stdout monitor to dispatch output to log handlers"""
        if not self.is_running:
            self.stdout_monitor = None
            return False
        try:
            data: bytes | None = stdout.read(262144)
        except BlockingIOError:
            data = None
        except ValueError:
            # The stream has already been closed.
            self.stdout_monitor = None
            return False
        if data is None and not (condition & GLib.IO_HUP):
            return True
        if not data:
            self.stdout_monitor = None
            return False

        # A readable event can arrive together with HUP. Drain pending data
        # before removing the watch at EOF.
        line = data.decode("utf-8", errors="ignore")
        if "winemenubuilder.exe" in line:
            return True
        for log_handler in self.log_handlers:
            log_handler(line)
        return True

    def execute_process(self, command: list[str], env: dict[str, str] | None = None) -> subprocess.Popen[bytes] | None:
        """Execute and return a subprocess"""

        env = env or {}

        # If a None gets into execute_process, we get annoying errors
        # that are hard to race. We'll try to repair the bad command or environment
        # instead, while emitting warnings.abs

        for i, item in enumerate(command):
            if not isinstance(item, str):
                logger.warning("Wrapper command contains a non-string: %s", command)
                command[i] = str(item) if item else ""

        if "" in env:
            del env[""]

        for key, value in env.items():
            if not isinstance(key, str) or key.isspace():
                logger.warning("Environment contains a non-string as a key %s=%s: %s", key, value, env)
                env = copy(env)  # can't del while iterating
                del env[key]
                continue

            if not isinstance(value, str):
                logger.warning("Environment contains a non-string as the value for the key: %s=%s: %s", key, value, env)
                env[key] = str(value) if value else ""

        if self.cwd and not system.path_exists(self.cwd):
            try:
                os.makedirs(self.cwd)
            except OSError:
                logger.error("Failed to create working directory, falling back to %s", self.fallback_cwd)
                self.cwd = "/tmp"
        try:
            return subprocess.Popen(  # pylint: disable=consider-using-with
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=self.cwd,
                env=env,
            )
        except OSError as ex:
            logger.exception("Failed to execute %s: %s", " ".join(command), ex)
            self.error = ex.strerror
            return None

    def stop(self) -> bool:
        """Stops the current game process and cleans up the instance"""
        # Prevent stop() being called again by the process exiting
        self.prevent_on_stop = True

        if self.game_process:
            try:
                self.game_process.terminate()
            except ProcessLookupError:
                # process already dead.
                pass

        resume_stop = self.stop_func()
        if not resume_stop:
            logger.warning("Stop execution halted by demand of stop_func")
            return False

        if self.stdout_monitor:
            GLib.source_remove(self.stdout_monitor)
            self.stdout_monitor = None

        self.is_running = False
        self.ready_state = False
        RUNNING_COMMANDS.discard(self)
        return True


def exec_command(command: str) -> MonitoredCommand:
    """Execute arbitrary command in a MonitoredCommand

    Used by the --exec command line flag.
    """
    command = MonitoredCommand(shlex.split(command), env={})  # runtime.get_env())
    command.start()
    return command
