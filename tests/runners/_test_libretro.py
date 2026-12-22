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
from lutris.runners.libretro import get_core_choices, get_libretro_cores, libretro
from lutris.util.test_config import setup_test_environment

setup_test_environment()


class TestLibretroCoreInfo(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.retroarch_dir = os.path.join(self.temp_dir.name, "runners/retroarch")
        for module, key, value in [
            (libretro_module, "RETROARCH_DIR", self.retroarch_dir),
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

    @patch("lutris.runners.libretro.requests.get")
    def test_failed_download_is_not_cached(self, mock_get):
        mock_get.side_effect = requests.ConnectionError("Read timed out.")
        with self.assertRaises(requests.ConnectionError):
            get_libretro_cores()
        self.write_core_info("mgba", "Game Boy Advance")
        self.assertEqual(get_libretro_cores(), [("mgba", "mgba", "Game Boy Advance")])

    def create_custom_retroarch(self, core, settings_line='libretro_info_path = "{info}"'):
        """Create a RetroArch config outside of Lutris that has info about one core"""
        root = Path(self.temp_dir.name)
        info = root / "custom info"
        info.mkdir()
        (info / f"{core}_libretro.info").write_text(
            f'display_name = "{core} (custom)"\ncategories = "Emulator"\nsystemname = "Nintendo DS"\n'
        )
        config_file = root / "retroarch.cfg"
        config_file.write_text(settings_line.format(info=info) + "\n")
        return MagicMock(runner_config={"config_file": str(config_file)}, game_config={"core": core})

    def test_choices_include_cores_of_custom_retroarch(self):
        self.write_core_info("mgba", "Game Boy Advance")
        # RetroArch looks next to the cores if there's no setting for the info files
        for setting in ("libretro_info_path", "libretro_directory"):
            with self.subTest(setting=setting), tempfile.TemporaryDirectory() as directory:
                with patch.object(self.temp_dir, "name", directory):
                    config = self.create_custom_retroarch("melondsds", setting + ' = "{info}"')
                self.assertEqual(
                    get_core_choices("core", config), [("melondsds (custom)", "melondsds"), ("mgba", "mgba")]
                )
        self.assertEqual(get_core_choices(), [("mgba", "mgba")])

    def test_core_in_both_places_is_listed_once(self):
        self.write_core_info("melondsds", "Nintendo DS")
        config = self.create_custom_retroarch("melondsds")
        self.assertEqual(get_core_choices("core", config), [("melondsds (custom)", "melondsds")])

    @patch("lutris.util.jobs.AsyncCall")
    @patch("lutris.runners.libretro.requests.get")
    def test_custom_cores_do_not_need_the_download(self, mock_get, mock_async_call):
        config = self.create_custom_retroarch("melondsds")
        self.assertEqual(get_core_choices("core", config), [("melondsds (custom)", "melondsds")])
        self.assertEqual(get_core_choices(), [])
        self.assertEqual(mock_async_call.call_count, 2)  # it is still downloaded in the background

        runner = libretro()
        runner.config = config
        self.assertEqual(runner.get_platform(), "Nintendo DS")
        mock_get.assert_not_called()

    def test_unreadable_custom_info_is_ignored(self):
        self.write_core_info("mgba", "Game Boy Advance")
        config = self.create_custom_retroarch("melondsds")
        broken_link = Path(self.temp_dir.name, "custom info", "broken_libretro.info")
        broken_link.symlink_to("missing")
        self.assertEqual(get_core_choices("core", config), [("mgba", "mgba")])

    def test_core_info_path_prefers_custom_retroarch(self):
        self.write_core_info("mgba", "Game Boy Advance")
        runner = libretro()
        runner.config = self.create_custom_retroarch("melondsds")
        self.assertEqual(
            runner.get_core_info_path("melondsds"),
            os.path.join(self.temp_dir.name, "custom info", "melondsds_libretro.info"),
        )
        self.assertEqual(
            runner.get_core_info_path("mgba"), os.path.join(self.retroarch_dir, "info", "mgba_libretro.info")
        )

    def test_use_managed_core_when_missing_from_configured_directory(self):
        retroarch = Path(self.retroarch_dir)
        (retroarch / "retroarch").touch()
        rom = retroarch / "game.gba"
        rom.touch()
        configured = Path(self.temp_dir.name) / "custom cores"
        configured.mkdir()
        config = retroarch / "retroarch.cfg"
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
        (retroarch / "retroarch.cfg").write_text(f'libretro_directory = "{configured}"\n')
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
