import os
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from lutris.runners.commands import wine as wine_commands
from lutris.util.test_config import setup_test_environment
from lutris.util.wine.cabinstall import CabInstaller

setup_test_environment()


class FakeUmuCommand:
    """Stands in for the MonitoredCommand running 'umu-run createprefix'; it exits after
    being polled a given number of times."""

    def __init__(self, polls_before_exit):
        self.polls_before_exit = polls_before_exit
        self.return_code = None

    def start(self):
        pass

    @property
    def game_process_has_exited(self):
        if self.polls_before_exit > 0:
            self.polls_before_exit -= 1
            return False
        return True


class TestCreateProtonPrefix(TestCase):
    def setUp(self):
        prefix_dir = tempfile.TemporaryDirectory()
        self.addCleanup(prefix_dir.cleanup)
        self.prefix = prefix_dir.name

    def create_prefix(self, umu_command):
        with (
            patch.object(wine_commands, "is_disallowed_fs", return_value=False),
            patch.object(wine_commands.proton, "is_umu_path", return_value=True),
            patch.object(wine_commands.proton, "is_proton_path", return_value=True),
            patch.object(wine_commands.proton, "update_proton_env"),
            patch.object(wine_commands.proton, "get_umu_path", return_value="umu-run"),
            patch.object(wine_commands, "MonitoredCommand", return_value=umu_command),
            patch.object(wine_commands, "WinePrefixManager"),
            patch.object(wine_commands.time, "sleep"),
        ):
            wine_commands.create_prefix(
                self.prefix,
                wine_path="/nonexistent/proton/files/bin/wine",
                arch="win64",
                runner=SimpleNamespace(system_config={"env": {}}),
            )

    def write_registry_files(self):
        for name in ("user.reg", "userdef.reg", "system.reg"):
            with open(os.path.join(self.prefix, name), "w", encoding="utf-8"):
                pass

    def test_waits_for_umu_to_exit_after_registry_files_appear(self):
        self.write_registry_files()
        umu_command = FakeUmuCommand(polls_before_exit=3)
        self.create_prefix(umu_command)
        self.assertEqual(umu_command.polls_before_exit, 0)

    def test_raises_if_umu_exits_without_creating_prefix(self):
        with self.assertRaises(RuntimeError):
            self.create_prefix(FakeUmuCommand(polls_before_exit=0))

    def test_relative_prefix_link_is_followed_from_its_own_directory(self):
        # The registry files are where the link really points, not where its
        # target would be if read relative to the current directory
        os.makedirs(os.path.join(self.prefix, "shared"))
        os.makedirs(os.path.join(self.prefix, "game"))
        os.symlink("../shared", os.path.join(self.prefix, "game", "pfx"))
        link = os.path.join(self.prefix, "game", "pfx")
        for name in ("user.reg", "userdef.reg", "system.reg"):
            with open(os.path.join(self.prefix, "shared", name), "w", encoding="utf-8"):
                pass
        self.prefix = link
        self.create_prefix(FakeUmuCommand(polls_before_exit=0))


class TestSetRegedit(TestCase):
    def get_reg_file_bytes(self, value_type="REG_SZ", key="Value", value="41,00,00,00"):
        contents = []

        def read_reg_file(path, **_kwargs):
            with open(path, "rb") as reg_file:
                contents.append(reg_file.read())

        with patch.object(wine_commands, "set_regedit_file", side_effect=read_reg_file):
            wine_commands.set_regedit("HKEY_CURRENT_USER\\\\Software\\\\Test", key, value, type=value_type)
        return contents[0]

    def get_reg_file(self, value_type="REG_SZ", key="Value", value="41,00,00,00"):
        return self.get_reg_file_bytes(value_type, key, value).decode("utf-16")

    def test_file_is_utf16_with_the_matching_header(self):
        # regedit picks the encoding from the byte-order mark; the version 5 header is
        # the one Windows itself writes in UTF-16 files.
        contents = self.get_reg_file_bytes()
        self.assertTrue(contents.startswith(b"\xff\xfe"))
        self.assertTrue(contents.decode("utf-16").startswith("Windows Registry Editor Version 5.00\n"))

    def test_non_ascii_text_is_kept(self):
        self.assertIn('"äöü"="äöü"', self.get_reg_file(key="äöü", value="äöü"))

    def test_value_types_are_written_with_their_numbers(self):
        # REG_EXPAND_SZ is type 2 and REG_MULTI_SZ is type 7
        self.assertIn('"Value"=hex(2):41,00,00,00', self.get_reg_file("REG_EXPAND_SZ"))
        self.assertIn('"Value"=hex(7):41,00,00,00', self.get_reg_file("REG_MULTI_SZ"))


class TestInstallCabComponent(TestCase):
    """A cab holds manifests for each architecture; their registry files must be applied
    with the prefix's own WINEARCH, since Wine refuses to run with any other."""

    def install(self, prefix_arch, registry_files):
        """Return the regedit, WINEARCH and file of each regedit run."""
        with (
            patch.object(CabInstaller, "extract_from_cab", return_value=[]),
            patch.object(CabInstaller, "get_registry_files", return_value=registry_files),
            patch.object(wine_commands.proton, "is_proton_path", return_value=False),
            patch.object(wine_commands.system, "path_exists", return_value=False),
            patch.object(wine_commands, "wineexec") as wineexec,
        ):
            wine_commands.install_cab_component(
                "/tmp/x.cab", "mfplat", "/opt/wine/bin/wine", prefix="/tmp/prefix", arch=prefix_arch
            )
        return [(call.args[0], call.kwargs["arch"], call.kwargs["args"]) for call in wineexec.call_args_list]

    def test_32_bit_components_use_the_32_bit_regedit_in_a_64_bit_prefix(self):
        runs = self.install("win64", [("/tmp/x86.reg", "win32"), ("/tmp/amd64.reg", "win64")])
        self.assertEqual(
            runs,
            [
                ("C:\\windows\\syswow64\\regedit.exe", "win64", "/S '/tmp/x86.reg'"),
                ("regedit", "win64", "/S '/tmp/amd64.reg'"),
            ],
        )

    def test_a_32_bit_prefix_uses_its_own_regedit(self):
        runs = self.install("win32", [("/tmp/x86.reg", "win32")])
        self.assertEqual(runs, [("regedit", "win32", "/S '/tmp/x86.reg'")])


class TestWineexecArguments(TestCase):
    def run_wineexec(self, executable, args):
        runner = SimpleNamespace(
            system_config={"disable_runtime": True, "prefer_system_libs": True},
            get_env=lambda disable_runtime: {},
            prelaunch=lambda executable=None: None,
        )
        with (
            patch.object(wine_commands, "is_prefix_directory", return_value=True),
            patch.object(wine_commands.proton, "is_proton_path", return_value=False),
            patch.object(wine_commands.proton, "is_umu_path", return_value=False),
            patch.object(wine_commands.system, "execute_with_error", return_value=("", "")) as execute,
        ):
            wine_commands.wineexec(
                executable,
                prefix="/tmp/prefix",
                args=args,
                wine_path="/opt/wine/bin/wine",
                runner=runner,
                blocking=True,
            )
        return execute.call_args.args[0]

    def test_msi_keeps_the_scripts_arguments(self):
        command = self.run_wineexec("/games/setup.msi", "/qn")
        self.assertEqual(command, ["/opt/wine/bin/wine", "msiexec", "/i", "/games/setup.msi", "/qn"])

    def test_exe_arguments_are_passed_as_given(self):
        command = self.run_wineexec("/games/setup.exe", "/S /VERYSILENT")
        self.assertEqual(command, ["/opt/wine/bin/wine", "/games/setup.exe", "/S", "/VERYSILENT"])


class TestWineexecMsiFolder(TestCase):
    """Umu can't tell where the .msi given to msiexec is, so its folder must be named."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.join(folder.name, "with space")
        os.makedirs(self.folder)
        self.msi = os.path.join(self.folder, "setup.msi")
        with open(self.msi, "w", encoding="utf-8"):
            pass

    def get_install_path(self, executable, args="", is_proton=True, env=None, wine_path="/opt/proton/files/bin/wine"):
        runner = SimpleNamespace(
            system_config={"disable_runtime": True, "prefer_system_libs": True},
            get_env=lambda disable_runtime: {},
            prelaunch=lambda executable=None: None,
        )
        with (
            patch.object(wine_commands, "is_prefix_directory", return_value=True),
            patch.object(wine_commands.proton, "is_proton_path", return_value=is_proton),
            patch.object(wine_commands.proton, "get_umu_path", return_value="umu-run"),
            patch.object(wine_commands.system, "execute_with_error", return_value=("", "")) as execute,
        ):
            wine_commands.wineexec(
                executable,
                prefix="/tmp/prefix",
                args=args,
                wine_path=wine_path,
                runner=runner,
                env=env,
                blocking=True,
            )
        return execute.call_args.kwargs["env"].get("STEAM_COMPAT_INSTALL_PATH")

    def test_folder_of_the_msi_is_set(self):
        args = '/i "%s" /q' % self.msi
        self.assertEqual(self.get_install_path("msiexec", args), self.folder)
        self.assertEqual(self.get_install_path(self.msi), self.folder)

    def test_folder_of_the_msi_is_set_for_the_default_version(self):
        """'ge-proton' is started through umu-run, it has no Proton path yet."""
        args = '/i "%s" /q' % self.msi
        self.assertEqual(self.get_install_path("msiexec", args, False, wine_path="/opt/umu/umu-run"), self.folder)

    def test_folder_of_a_log_is_not_used(self):
        log = os.path.join(os.path.dirname(self.folder), "setup.log")
        with open(log, "w", encoding="utf-8"):
            pass
        args = '/l*v "%s" /i "%s"' % (log, self.msi)
        self.assertEqual(self.get_install_path("msiexec", args), self.folder)

    def test_folder_from_the_configuration_is_kept(self):
        env = {"STEAM_COMPAT_INSTALL_PATH": "/games"}
        self.assertEqual(self.get_install_path("msiexec", '/i "%s"' % self.msi, env=env), "/games")

    def test_folder_is_left_to_umu_for_other_programs(self):
        self.assertIsNone(self.get_install_path("/games/setup.exe", '"%s"' % self.msi))

    def test_folder_is_not_set_without_proton(self):
        self.assertIsNone(self.get_install_path("msiexec", '/i "%s"' % self.msi, is_proton=False))


class TestWineexecUmuEnv(TestCase):
    def test_umu_run_gets_the_proton_environment(self):
        """'ge-proton' is started through umu-run, which is not a Proton path, but still needs
        the Proton environment; without PROTONPATH, umu would download UMU-Proton instead."""
        runner = SimpleNamespace(
            system_config={"disable_runtime": True, "prefer_system_libs": True},
            get_env=lambda disable_runtime: {},
            prelaunch=lambda executable=None: None,
        )
        with (
            patch.object(wine_commands, "is_prefix_directory", return_value=True),
            patch.object(wine_commands.proton, "is_proton_path", return_value=False),
            patch.object(wine_commands.system, "execute_with_error", return_value=("", "")) as execute,
        ):
            wine_commands.wineexec(
                "winecfg.exe", prefix="/tmp/prefix", wine_path="/opt/umu/umu-run", runner=runner, blocking=True
            )

        env = execute.call_args.kwargs["env"]
        self.assertEqual(env["PROTONPATH"], "GE-Proton")
        self.assertIn("GAMEID", env)
        self.assertEqual(execute.call_args.args[0][0], "/opt/umu/umu-run")


class TestWineexecWithoutPrefix(TestCase):
    def test_wine_uses_its_default_prefix(self):
        runner = SimpleNamespace(
            system_config={"disable_runtime": True, "prefer_system_libs": True},
            get_env=lambda disable_runtime: {},
            prelaunch=lambda executable=None: None,
        )
        with (
            patch.object(wine_commands, "create_prefix") as create_prefix,
            patch.object(wine_commands.proton, "is_proton_path", return_value=False),
            patch.object(wine_commands.proton, "is_umu_path", return_value=False),
            patch.object(wine_commands.system, "execute_with_error", return_value=("", "")) as execute,
        ):
            wine_commands.wineexec(
                "winecfg.exe", prefix=None, wine_path="/opt/wine/bin/wine", runner=runner, blocking=True
            )

        create_prefix.assert_not_called()
        self.assertNotIn("WINEPREFIX", execute.call_args.kwargs["env"])


class TestOpenWineTerminal(TestCase):
    def open_wine_terminal(self, prefix, working_dir):
        with (
            patch.object(wine_commands, "find_winetricks", return_value=("winetricks", None, {})),
            patch.object(wine_commands.proton, "is_proton_path", return_value=False),
            patch.object(wine_commands, "get_shell_command", return_value="shell") as get_shell_command,
            patch.object(wine_commands.system, "spawn"),
        ):
            wine_commands.open_wine_terminal(
                terminal="xterm",
                wine_path="/opt/wine/bin/wine",
                prefix=prefix,
                working_dir=working_dir,
                env=None,
                system_winetricks=False,
            )
        cwd, env, _aliases = get_shell_command.call_args.args
        return cwd, env

    def test_shell_starts_in_the_working_dir_with_the_prefix(self):
        cwd, env = self.open_wine_terminal("/games/prefix", "/games/prefix")
        self.assertEqual(cwd, "/games/prefix")
        self.assertEqual(env["WINEPREFIX"], "/games/prefix")

    def test_without_a_prefix_wine_uses_its_default(self):
        cwd, env = self.open_wine_terminal(None, "/games/game")
        self.assertEqual(cwd, "/games/game")
        self.assertNotIn("WINEPREFIX", env)
