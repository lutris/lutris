import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from lutris import settings
from lutris.gui.dialogs.delegates import InstallUIDelegate
from lutris.runners import libretro as libretro_module
from lutris.runners.libretro import get_libretro_cores, libretro
from lutris.util.libretro import RetroConfig
from lutris.util.test_config import setup_test_environment

setup_test_environment()

ARCH = "x86_64"
RETROARCH_VERSION = "1.22.2"
RETROARCH_BUILD = f"{RETROARCH_VERSION}-{ARCH}"
RETROARCH_URL = "https://example.com/libretro.tar.gz"
CORE = "mgba"
CORE_FILE = "mgba_libretro.so"
CORE_URL = "https://example.com/libretro-mgba.tar.gz"
DROPPED_CORE_FILE = "4do_libretro.so"
NEW_CONTENT = b"new"


class ArchiveDelegate(InstallUIDelegate):
    """Provides locally made archives instead of downloading them"""

    def __init__(self, archives):
        self.archives = archives

    def download_install_file(self, url, destination):
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as archive:
            archive.write(self.archives[url])
        return True


def make_archive(path, content=NEW_CONTENT):
    """Return an archive of a single file"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        file_info = tarfile.TarInfo(path)
        file_info.size = len(content)
        archive.addfile(file_info, io.BytesIO(content))
    return buffer.getvalue()


def get_version_info(version, url):
    return {"version": version, "architecture": ARCH, "url": url, "runtime": "steamrt4"}


class TestLibretroCoreInfo(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.retroarch_dir = os.path.join(self.temp_dir.name, "runners/retroarch")
        self.config_dir = os.path.join(self.temp_dir.name, "config/retroarch")
        for module, key, value in [
            (libretro_module, "RETROARCH_DIR", self.retroarch_dir),
            (libretro_module, "RETROARCH_CONFIG_DIR", self.config_dir),
            (settings, "RUNNER_DIR", os.path.join(self.temp_dir.name, "runners")),
            (settings, "CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
        ]:
            os.makedirs(value, exist_ok=True)
            patcher = patch.object(module, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        get_libretro_cores.cache_clear()
        self.addCleanup(get_libretro_cores.cache_clear)
        self.addCleanup(self.temp_dir.cleanup)

    @patch("lutris.runners.libretro.requests.get")
    def test_init_does_not_download_core_info(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("Read timed out.")
        libretro()
        mock_get.assert_not_called()

    def write_core_info(self, core, systemname):
        info_path = os.path.join(self.retroarch_dir, "info")
        os.makedirs(info_path, exist_ok=True)
        with open(os.path.join(info_path, "%s_libretro.info" % core), "w", encoding="utf-8") as info_file:
            info_file.write('display_name = "%s"\n' % core)
            info_file.write('categories = "Emulator"\n')
            info_file.write('systemname = "%s"\n' % systemname)

    def get_platform(self, core):
        runner = libretro()
        runner.config = MagicMock()
        runner.config.game_config = {"core": core}
        return runner.get_platform()

    def test_get_platform_maps_core_system(self):
        self.write_core_info("mgba", "Game Boy Advance")
        self.assertEqual(self.get_platform("mgba"), "Nintendo Game Boy Advance")

    def test_get_platform_keeps_unmapped_core_system(self):
        self.write_core_info("puae", "Amiga")
        self.assertEqual(self.get_platform("puae"), "Amiga")

    def test_prelaunch_installs_firmware_in_configured_system_directory(self):
        root = Path(self.temp_dir.name)
        bios = root / "bios"
        bios.mkdir()
        (bios / "source.bin").write_bytes(b"test")
        system_dir = root / "custom system"
        config = root / "retroarch.cfg"
        config.write_text(f'system_directory = "{system_dir}"\n')
        info = Path(self.retroarch_dir) / "info" / "test_libretro.info"
        info.parent.mkdir()
        info.write_text(
            'firmware_count = "1"\n'
            'firmware0_path = "firmware.bin"\n'
            'notes = "(!) firmware.bin (md5): 098f6bcd4621d373cade4e832627b4f6"\n'
        )
        runner = libretro()
        runner.config = MagicMock(game_config={"core": "test"}, runner_config={"config_file": str(config)})
        with (
            patch.object(libretro_module, "LutrisConfig") as lutris_config,
            patch("lutris.util.retroarch.firmware.FIRMWARE_CACHE_PATH", str(root / "bios-files.json")),
        ):
            lutris_config.return_value.raw_system_config = {"bios_path": str(bios)}
            runner.prelaunch()

        self.assertEqual((system_dir / "firmware.bin").read_bytes(), b"test")

    def prelaunch_with_firmware(self, firmware_path):
        bios = Path(self.temp_dir.name) / "bios"
        bios.mkdir()
        (bios / "source.bin").write_bytes(b"test")
        info = Path(self.retroarch_dir) / "info" / "test_libretro.info"
        info.parent.mkdir()
        info.write_text(
            'firmware_count = "1"\n'
            f'firmware0_path = "{firmware_path}"\n'
            'notes = "(!) firmware.bin (md5): 098f6bcd4621d373cade4e832627b4f6"\n'
        )
        with (
            patch.object(libretro_module, "LutrisConfig") as lutris_config,
            patch("lutris.util.retroarch.firmware.FIRMWARE_CACHE_PATH", os.path.join(self.temp_dir.name, "bios.json")),
        ):
            lutris_config.return_value.raw_system_config = {"bios_path": str(bios)}
            self.prelaunch()

    def test_prelaunch_installs_firmware_in_its_subfolder(self):
        self.prelaunch_with_firmware("dc/firmware.bin")

        system_dir = Path(self.config_dir) / "system"
        self.assertEqual((system_dir / "dc" / "firmware.bin").read_bytes(), b"test")
        self.assertFalse((system_dir / "firmware.bin").exists())

    def test_prelaunch_keeps_firmware_inside_the_system_directory(self):
        outside = Path(self.temp_dir.name) / "firmware.bin"
        self.prelaunch_with_firmware(outside)

        self.assertFalse(outside.exists())

    def test_prelaunch_keeps_firmware_inside_with_a_symlinked_subfolder(self):
        shared = Path(self.temp_dir.name) / "shared" / "dc"
        shared.mkdir(parents=True)
        system_dir = Path(self.config_dir) / "system"
        system_dir.mkdir(parents=True)
        (system_dir / "dc").symlink_to(shared)

        self.prelaunch_with_firmware("dc/../firmware.bin")

        self.assertFalse((shared.parent / "firmware.bin").exists())

    def prelaunch(self, runner_config=None):
        runner = libretro()
        runner.config = MagicMock(game_config={"core": "test"}, runner_config=runner_config or {})
        runner.prelaunch()
        return RetroConfig(runner.get_config_file())

    def make_build(self, *path_parts):
        build_dir = Path(self.retroarch_dir, *path_parts)
        build_dir.mkdir(parents=True, exist_ok=True)
        (build_dir / "retroarch").touch()
        return build_dir

    def test_new_config_keeps_user_files_out_of_the_runner_dir(self):
        build_dir = self.make_build()

        retro_config = self.prelaunch()

        self.assertEqual(retro_config.config_path, os.path.join(self.config_dir, "retroarch.cfg"))
        self.assertEqual(retro_config["system_directory"], os.path.join(self.config_dir, "system"))
        self.assertEqual(retro_config["screenshot_directory"], os.path.join(self.config_dir, "screenshots"))
        self.assertEqual(retro_config["assets_directory"], str(build_dir / "assets"))
        self.assertEqual(retro_config["libretro_directory"], os.path.join(self.retroarch_dir, "cores"))
        self.assertEqual(os.listdir(self.retroarch_dir), ["retroarch"])

    def test_legacy_config_and_user_files_are_moved_out_of_the_runner_dir(self):
        """Older versions of Lutris left the config, the BIOS files... in the runner directory."""
        build_dir = self.make_build()
        custom_shaders = Path(self.temp_dir.name) / "my shaders"
        (build_dir / "system").mkdir()
        (build_dir / "system" / "bios.bin").write_bytes(b"bios")
        (build_dir / "retroarch.cfg").write_text(
            f'system_directory = "{build_dir / "system"}"\n'
            f'assets_directory = "{build_dir / "assets"}"\n'
            f'video_shader_dir = "{custom_shaders}"\n'
            'video_shader = ""\n'
            'video_fullscreen = "true"\n'
        )

        retro_config = self.prelaunch()

        self.assertEqual(retro_config.config_path, os.path.join(self.config_dir, "retroarch.cfg"))
        self.assertEqual(retro_config["system_directory"], os.path.join(self.config_dir, "system"))
        self.assertEqual(Path(self.config_dir, "system", "bios.bin").read_bytes(), b"bios")
        self.assertEqual(retro_config["assets_directory"], str(build_dir / "assets"))
        self.assertEqual(retro_config["video_shader_dir"], str(custom_shaders))
        self.assertIs(retro_config["video_fullscreen"], True)
        self.assertIn("video_shader", retro_config.keys())
        self.assertIsNone(retro_config["screenshot_directory"])
        self.assertEqual(os.listdir(self.retroarch_dir), ["retroarch"])

    def test_config_follows_the_build_in_use(self):
        """An update installs the build in another folder and deletes the previous one."""
        self.make_build()
        self.prelaunch()
        os.remove(os.path.join(self.retroarch_dir, "retroarch"))
        build_dir = self.make_build("1.21.0-x86_64")

        retro_config = self.prelaunch()

        self.assertEqual(retro_config["assets_directory"], str(build_dir / "assets"))
        self.assertEqual(retro_config["libretro_directory"], os.path.join(self.retroarch_dir, "cores"))
        self.assertEqual(retro_config["system_directory"], os.path.join(self.config_dir, "system"))

    def test_existing_config_outside_the_runner_dir_is_left_alone(self):
        self.make_build()
        content = 'system_directory = "/somewhere/system"\nassets_directory = "default"\n# mine\n'
        config = Path(self.temp_dir.name) / "custom.cfg"
        config.write_text(content)
        (Path(self.retroarch_dir) / "system").mkdir()
        (Path(self.retroarch_dir) / "system" / "bios.bin").write_bytes(b"bios")

        self.prelaunch({"config_file": str(config)})

        self.assertEqual(config.read_text(), content)
        self.assertEqual(Path(self.config_dir, "system", "bios.bin").read_bytes(), b"bios")

    @patch("lutris.runners.libretro.requests.get")
    def test_failed_download_is_not_cached(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("Read timed out.")
        with self.assertRaises(requests.ConnectionError):
            get_libretro_cores()
        self.write_core_info("mgba", "Game Boy Advance")
        self.assertEqual(get_libretro_cores(), [("mgba", "mgba", "Game Boy Advance")])

    def test_use_managed_core_when_missing_from_configured_directory(self):
        retroarch = Path(self.retroarch_dir)
        (retroarch / "retroarch").touch()
        rom = retroarch / "game.gba"
        rom.touch()
        configured = Path(self.temp_dir.name) / "custom cores"
        configured.mkdir()
        config = Path(self.config_dir) / "retroarch.cfg"
        config.write_text(f'libretro_directory = "{configured}"\n')
        runner = libretro()
        runner.config = MagicMock(
            game_config={"core": "mgba", "main_file": str(rom)}, runner_config={}, system_config={}
        )
        self.assertFalse(runner.check_installed())

        managed_core = retroarch / "cores" / "mgba_libretro.so"
        managed_core.parent.mkdir()
        managed_core.touch()
        self.assertTrue(runner.check_installed())
        self.assertIn(f"--libretro={managed_core}", runner.play()["command"])

        custom_core = configured / "mgba_libretro.so"
        custom_core.touch()
        self.assertIn(f"--libretro={custom_core}", runner.play()["command"])

    def test_version_uninstall_only_targets_cores_installed_by_lutris(self):
        retroarch = Path(self.retroarch_dir)
        (retroarch / "retroarch").touch()
        managed = retroarch / "cores"
        managed.mkdir()
        configured = Path(self.temp_dir.name) / "custom cores"
        configured.mkdir()
        (Path(self.config_dir) / "retroarch.cfg").write_text(f'libretro_directory = "{configured}"\n')
        runner = libretro()
        runner.config = MagicMock(runner_config={}, game_config={})

        for core in ("managed", "both"):
            (managed / f"{core}_libretro.so").touch()
        for core in ("external", "both"):
            (configured / f"{core}_libretro.so").touch()

        for core in ("managed", "both"):
            with self.subTest(core=core), patch("lutris.util.system.remove_folder") as remove:
                runner.uninstall(version=core)
                remove.assert_called_once_with(str(managed / f"{core}_libretro.so"), None)

        with patch("lutris.util.system.remove_folder") as remove:
            runner.uninstall(version="external")
            remove.assert_not_called()

    @staticmethod
    def _create_tarfile(arcpath, file_info, data: bytes):
        with tarfile.open(arcpath, "w:gz") as archive:
            file_info.size = len(data)
            archive.addfile(file_info, io.BytesIO(data))

    @patch("lutris.runners.libretro.requests.get")
    def test_specific_core_can_uninstall(self, mock_get):
        runner = libretro()
        # Make sure that libretro is mocked as installed
        with patch("lutris.runners.runner.Runner.is_installed", return_value=True) as _mock_is_installed:
            core_archive_name = "mgba.tar.gz"
            download_url = Path(self.temp_dir.name) / core_archive_name
            core_soname = "mgba_libretro.so"
            self._create_tarfile(download_url, tarfile.TarInfo(core_soname), b"")

            def mock_get_core_version(version):
                if version == "mgba":
                    return {"version": "mgba", "url": f"file://{download_url}"}
                else:
                    return {}

            runner.get_runner_version = MagicMock(side_effect=mock_get_core_version)
            runner.install(InstallUIDelegate(), "mgba")
            core_dir = Path(self.temp_dir.name) / "runners/retroarch/cores"
            files = list(core_dir.iterdir())
            self.assertGreater(len(files), 0)
            self.assertEqual(files[0].name, core_soname)

            # Because the test uses a temporary directory to store the retro cores,
            # the TrashPortal can't trash a file in a system directory such a /tmp
            # therefore just check that the system.remove_folder method is invoked
            # with the libretro core path

            with patch("lutris.util.system.remove_folder") as mock_remove_folder:
                runner.uninstall(version="mgba")
                mock_remove_folder.assert_called_with(runner.get_core_path("mgba"), None)

    def make_runner_file(self, *path_parts):
        path = os.path.join(self.retroarch_dir, *path_parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as runner_file:
            runner_file.write(b"old")
        return path

    def use_published_builds(self):
        """Publish a build of RetroArch for a runtime as the default, and a core"""
        retroarch_info = get_version_info(RETROARCH_VERSION, RETROARCH_URL)
        builds = {None: retroarch_info, RETROARCH_VERSION: retroarch_info, CORE: get_version_info(CORE, CORE_URL)}
        for function, side_effect in (
            ("get_runner_version_from_cache", lambda _name, _version: retroarch_info),
            ("get_default_runner_version_info", lambda _name, version=None: builds.get(version)),
        ):
            patcher = patch("lutris.runners.runner." + function, side_effect=side_effect)
            patcher.start()
            self.addCleanup(patcher.stop)
        return ArchiveDelegate({RETROARCH_URL: make_archive("libretro/retroarch"), CORE_URL: make_archive(CORE_FILE)})

    def read_runner_file(self, *path_parts):
        with open(os.path.join(self.retroarch_dir, *path_parts), "rb") as runner_file:
            return runner_file.read()

    def test_retroarch_update_keeps_the_cores_and_updates_them(self):
        delegate = self.use_published_builds()
        for path_parts in (
            ("retroarch",),
            ("assets", "ozone.png"),
            ("cores", CORE_FILE),
            ("cores", DROPPED_CORE_FILE),
            ("info", "mgba_libretro.info"),
        ):
            self.make_runner_file(*path_parts)
        runner = libretro()
        self.assertEqual(runner.get_available_update()["version"], RETROARCH_VERSION)

        backup_path = runner.update(delegate)

        self.assertEqual(sorted(os.listdir(self.retroarch_dir)), [RETROARCH_BUILD, "cores", "info"])
        self.assertEqual(runner.get_executable(), os.path.join(self.retroarch_dir, RETROARCH_BUILD, "retroarch"))
        self.assertEqual(sorted(os.listdir(backup_path)), ["assets", "retroarch"])
        self.assertEqual(self.read_runner_file("cores", CORE_FILE), NEW_CONTENT)
        # A core that is no longer published stays as it is
        self.assertEqual(self.read_runner_file("cores", DROPPED_CORE_FILE), b"old")
        self.assertIsNone(runner.get_available_update())

    def test_cores_made_for_a_runtime_are_installed_with_the_other_cores(self):
        delegate = self.use_published_builds()
        self.make_runner_file(RETROARCH_BUILD, "retroarch")
        callback = MagicMock()

        libretro().install(delegate, CORE, callback)

        self.assertEqual(sorted(os.listdir(self.retroarch_dir)), [RETROARCH_BUILD, "cores"])
        self.assertEqual(self.read_runner_file("cores", CORE_FILE), NEW_CONTENT)
        callback.assert_called_once()

    def test_installing_a_core_installs_retroarch_first(self):
        delegate = self.use_published_builds()

        # Whatever RetroArch the system has, Lutris has none
        with patch("lutris.runners.runner.Runner.is_installed", return_value=False):
            libretro().install(delegate, CORE)

        self.assertEqual(self.read_runner_file(RETROARCH_BUILD, "retroarch"), NEW_CONTENT)
        self.assertEqual(self.read_runner_file("cores", CORE_FILE), NEW_CONTENT)
