import hashlib
import os
import shutil
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.config import LutrisConfig
from lutris.exceptions import LibraryDownloadError
from lutris.installer.interpreter import ScriptInterpreter
from lutris.runner_interpreter import get_launch_parameters
from lutris.runners import import_runner
from lutris.runners.wine import wine
from lutris.util import http, shared_libraries
from lutris.util.shared_libraries import Library
from lutris.util.steam_runtime import Runtime
from lutris.util.test_config import setup_test_environment
from lutris.util.wine import proton

setup_test_environment()

PNG = "libpng12.so.0"
SDL = "libSDL-1.2.so.0"
I386 = "i386"
X86_64 = "x86_64"
OLD_VERSION = "1.2.50"
NEW_VERSION = "1.2.54"
UMU_PATH = "/opt/umu/umu-run"
GAME_COMMAND = ["/games/quake/quake"]
GAME_LIBRARY_PATH = "/games/quake/lib"
# The wrappers enabled by default depend on what the system has installed
NO_WRAPPERS = {"gamemode": False, "mangohud": False, "gamescope": False}


def get_content(library, version):
    return f"{library.soname} {library.architecture} {version}".encode()


class FakeLibraryServer:
    """Stands in for the Lutris API and the storage the libraries are downloaded from"""

    def __init__(self):
        self.builds = []
        self.requested_urls = []
        self.downloads = []
        self.is_online = True

    def add(self, library, version, checksum=None):
        content = get_content(library, version)
        info = {
            "soname": library.soname,
            "architecture": library.architecture,
            "version": version,
            "url": f"https://example.com/{library.architecture}/{version}/{library.soname}",
            "sha256": checksum or hashlib.sha256(content).hexdigest(),
        }
        # Like the API, the most recent build comes first
        self.builds.insert(0, (info, content))

    def request(self, url):
        server = self

        class Request:
            def get(self):
                if not server.is_online:
                    raise http.HTTPError("offline")
                server.requested_urls.append(url)
                return self

            @property
            def json(self):
                return [info for info, _content in server.builds]

        return Request()

    def download_file(self, url, dest, overwrite=False, raise_errors=False):
        if not self.is_online:
            raise http.HTTPError("offline")
        self.downloads.append(url)
        for info, content in self.builds:
            if info["url"] == url:
                with open(dest, "wb") as library_file:
                    library_file.write(content)
                return dest
        return None


class LibraryTestCase(TestCase):
    def setUp(self):
        self.library_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.library_dir)
        self.server = FakeLibraryServer()
        for target, attribute, value in (
            (shared_libraries, "LIBRARY_STORE_DIR", os.path.join(self.library_dir, "store")),
            (shared_libraries, "LIBRARY_SETS_DIR", os.path.join(self.library_dir, "sets")),
            (http, "Request", self.server.request),
            (http, "download_file", self.server.download_file),
        ):
            patcher = patch.object(target, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestParseLibraries(TestCase):
    def test_each_architecture_is_a_library(self):
        libraries = shared_libraries.parse_libraries({PNG: "x86_64, i386", SDL: I386})
        self.assertEqual(libraries, [Library(SDL, I386), Library(PNG, I386), Library(PNG, X86_64)])

    def test_no_architecture_means_the_one_of_the_machine(self):
        with patch.object(shared_libraries.LINUX_SYSTEM, "arch", X86_64):
            self.assertEqual(shared_libraries.parse_libraries({PNG: ""}), [Library(PNG, X86_64)])

    def test_invalid_entries_are_skipped(self):
        option_value = {"../../etc/passwd.so": I386, "/lib/libc.so.6": I386, "notalibrary": I386, PNG: "mips"}
        self.assertEqual(shared_libraries.parse_libraries(option_value), [])
        self.assertEqual(shared_libraries.parse_libraries([PNG]), [])
        self.assertEqual(shared_libraries.parse_libraries(None), [])


class TestInstallLibraries(LibraryTestCase):
    def test_libraries_are_downloaded_and_linked(self):
        png, sdl = Library(PNG, I386), Library(SDL, X86_64)
        self.server.add(png, NEW_VERSION)
        self.server.add(sdl, NEW_VERSION)
        option_value = {PNG: I386, SDL: X86_64}
        shared_libraries.install_libraries(option_value)

        i386_path, x86_64_path = shared_libraries.get_library_paths(option_value)
        png_link = os.path.join(i386_path, PNG)
        self.assertTrue(os.path.islink(png_link))
        self.assertTrue(os.path.realpath(png_link).startswith(shared_libraries.LIBRARY_STORE_DIR))
        with open(png_link, "rb") as library_file:
            self.assertEqual(library_file.read(), get_content(png, NEW_VERSION))
        self.assertEqual(os.listdir(x86_64_path), [SDL])

    def test_the_most_recent_build_is_downloaded(self):
        png = Library(PNG, I386)
        self.server.add(png, OLD_VERSION)
        self.server.add(png, NEW_VERSION)
        shared_libraries.install_libraries({PNG: I386})
        with open(shared_libraries.get_installed_library_path(png), "rb") as library_file:
            self.assertEqual(library_file.read(), get_content(png, NEW_VERSION))

    def test_installed_libraries_are_not_downloaded_again(self):
        self.server.add(Library(PNG, I386), NEW_VERSION)
        shared_libraries.install_libraries({PNG: I386})
        self.server.is_online = False
        shared_libraries.install_libraries({PNG: I386})
        self.assertEqual(len(self.server.downloads), 1)

    def test_games_share_the_library_files(self):
        png = Library(PNG, I386)
        self.server.add(png, NEW_VERSION)
        self.server.add(Library(SDL, I386), NEW_VERSION)
        shared_libraries.install_libraries({PNG: I386})
        shared_libraries.install_libraries({PNG: I386, SDL: I386})
        self.assertEqual(len(self.server.downloads), 2)
        (first_path,) = shared_libraries.get_library_paths({PNG: I386})
        (second_path,) = shared_libraries.get_library_paths({PNG: I386, SDL: I386})
        self.assertNotEqual(first_path, second_path)
        self.assertEqual(
            os.path.realpath(os.path.join(first_path, PNG)), os.path.realpath(os.path.join(second_path, PNG))
        )

    def test_only_the_requested_architecture_is_asked_for(self):
        self.server.add(Library(PNG, I386), NEW_VERSION)
        shared_libraries.install_libraries({PNG: I386})
        (url,) = self.server.requested_urls
        self.assertIn("architecture=i386", url)
        self.assertIn("soname=libpng12.so.0", url)

    def test_a_wrong_checksum_is_rejected(self):
        png = Library(PNG, I386)
        self.server.add(png, NEW_VERSION, checksum="0" * 64)
        with self.assertRaises(LibraryDownloadError):
            shared_libraries.install_libraries({PNG: I386})
        self.assertIsNone(shared_libraries.get_installed_library_path(png))
        self.assertEqual(shared_libraries.get_library_paths({PNG: I386}), [])

    def test_unknown_libraries_are_reported(self):
        with self.assertRaises(LibraryDownloadError) as raised:
            shared_libraries.install_libraries({PNG: I386})
        self.assertIn(PNG, raised.exception.message)

    def test_being_offline_is_reported(self):
        self.server.add(Library(PNG, I386), NEW_VERSION)
        self.server.is_online = False
        with self.assertRaises(LibraryDownloadError):
            shared_libraries.install_libraries({PNG: I386})

    def test_no_libraries_means_nothing_to_do(self):
        shared_libraries.install_libraries({})
        self.assertEqual(self.server.requested_urls, [])
        self.assertEqual(shared_libraries.get_library_paths({}), [])


class TestLibraryLaunchParameters(LibraryTestCase):
    def setUp(self):
        super().setUp()
        umu_patch = patch.object(proton, "get_umu_path", return_value=UMU_PATH)
        umu_patch.start()
        self.addCleanup(umu_patch.stop)
        # The DLL managers need their runtime components installed, and only affect DLL overrides
        dll_patch = patch.object(wine, "get_dll_managers", return_value={})
        dll_patch.start()
        self.addCleanup(dll_patch.stop)
        self.server.add(Library(PNG, I386), NEW_VERSION)
        self.option_value = {PNG: I386}

    def get_launch_parameters(self, runner_name, runtime):
        runner = import_runner(runner_name)(LutrisConfig(runner_slug=runner_name))
        runner.system_config.update(NO_WRAPPERS)
        runner.system_config.update({"runtime": runtime.value, "libraries": self.option_value})
        runner.install_libraries()
        gameplay_info = {"command": list(GAME_COMMAND), "ld_library_path": GAME_LIBRARY_PATH}
        return get_launch_parameters(runner, gameplay_info)

    def test_libraries_are_on_the_library_path_inside_a_container(self):
        command, env = self.get_launch_parameters("linux", Runtime.SCOUT)
        (library_path,) = shared_libraries.get_library_paths(self.option_value)
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertIn(f"{GAME_LIBRARY_PATH}:{library_path}", command)

    def test_libraries_are_on_the_library_path_on_the_host(self):
        command, env = self.get_launch_parameters("linux", Runtime.HOST)
        (library_path,) = shared_libraries.get_library_paths(self.option_value)
        self.assertEqual(command, GAME_COMMAND)
        self.assertTrue(env["LD_LIBRARY_PATH"].startswith(f"{GAME_LIBRARY_PATH}:{library_path}"))

    def test_wine_gets_no_libraries(self):
        _command, env = self.get_launch_parameters("wine", Runtime.HOST)
        self.assertEqual(self.server.downloads, [])
        self.assertNotIn(shared_libraries.LIBRARY_SETS_DIR, env.get("LD_LIBRARY_PATH", ""))


class TestInstallerLibraries(LibraryTestCase):
    def get_interpreter(self, script):
        installer = {
            "script": {"game": {"exe": "test"}, **script},
            "version": "test",
            "game_slug": "test",
            "name": "test",
            "slug": "test",
            "runner": "linux",
        }
        interpreter = ScriptInterpreter(installer)
        finish_patch = patch.object(interpreter, "_finish_install")
        self.finish_install = finish_patch.start()
        self.addCleanup(finish_patch.stop)
        return interpreter

    def test_installing_a_game_downloads_its_libraries(self):
        png = Library(PNG, I386)
        self.server.add(png, NEW_VERSION)
        interpreter = self.get_interpreter({"system": {"libraries": {PNG: I386}}})
        with patch("lutris.installer.interpreter.AsyncCall") as async_call:
            interpreter._iter_commands()
        self.finish_install.assert_not_called()
        install_libraries, on_libraries_installed = async_call.call_args.args
        on_libraries_installed(install_libraries(), None)
        self.assertIsNotNone(shared_libraries.get_installed_library_path(png))
        self.finish_install.assert_called_once_with()

    def test_a_failed_download_does_not_fail_the_installation(self):
        interpreter = self.get_interpreter({"system": {"libraries": {PNG: I386}}})
        interpreter._on_libraries_installed(None, LibraryDownloadError([PNG]))
        self.finish_install.assert_called_once_with()

    def test_games_without_libraries_finish_right_away(self):
        interpreter = self.get_interpreter({})
        interpreter._iter_commands()
        self.finish_install.assert_called_once_with()
