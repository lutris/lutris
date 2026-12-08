import logging
from unittest.mock import MagicMock, patch

from lutris import runners
from lutris.config import LutrisConfig
from lutris.util.test_config import setup_test_environment
from tests._test_pga import DatabaseTester

LOGGER = logging.getLogger(__name__)
setup_test_environment()


class ImportRunnerTest(DatabaseTester):
    def test_runner_modules(self):
        runner_list = runners.__all__
        self.assertIn("linux", runner_list)
        self.assertIn("wine", runner_list)
        self.assertIn("libretro", runner_list)
        self.assertIn("fsuae", runner_list)

    def test_import_module(self):
        for runner_name in runners.__all__:
            runner_class = runners.import_runner(runner_name)
            self.assertEqual(runner_class().__class__.__name__, runner_name)

    def test_options(self):
        for runner_name in runners.__all__:
            LOGGER.info("Importing %s", runner_name)
            runner_class = runners.import_runner(runner_name)
            runner = runner_class()
            self.assertTrue(hasattr(runner, "game_options"), "%s doesn't have game options" % runner_name)
            self.assertTrue(hasattr(runner, "runner_options"))
            for option in runner.game_options:
                self.assertIn("type", option)
                self.assertFalse(option["type"] == "single")

    def test_get_system_config(self):
        def fake_yaml_reader(path):
            if not path:
                return {}
            if "system.yml" in path:
                return {"system": {"resolution": "640x480"}}
            return {}

        with patch("lutris.config.read_yaml_from_file") as yaml_reader:
            yaml_reader.side_effect = fake_yaml_reader
            wine_runner = runners.import_runner("wine")
            wine = wine_runner()
            self.assertEqual(wine.system_config.get("resolution"), "640x480")

    def test_runner_config_overrides_system_config(self):
        def fake_yaml_reader(path):
            if not path:
                return {}
            if "system.yml" in path:
                return {"resolution": "640x480"}
            if "wine.yml" in path:
                return {"system": {"resolution": "800x600"}}
            return {}

        with patch("lutris.config.read_yaml_from_file") as yaml_reader:
            yaml_reader.side_effect = fake_yaml_reader
            wine_runner = runners.import_runner("wine")
            wine = wine_runner()
            self.assertEqual(wine.system_config.get("resolution"), "800x600")

    def test_game_config_overrides_all(self):
        def fake_yaml_reader(path):
            if not path:
                return {}
            if "system.yml" in path:
                return {"system": {"resolution": "640x480"}}
            if "wine.yml" in path:
                return {"system": {"resolution": "800x600"}}
            if "rage.yml" in path:
                return {"system": {"resolution": "1920x1080"}}
            return {}

        with patch("lutris.config.read_yaml_from_file") as yaml_reader:
            yaml_reader.side_effect = fake_yaml_reader
            wine_runner = runners.import_runner("wine")
            game_config = LutrisConfig(game_config_id="rage", runner_slug="wine")
            wine = wine_runner(game_config)
            self.assertEqual(wine.system_config.get("resolution"), "1920x1080")

    def test_system_config_with_no_system_yml(self):
        def fake_yaml_reader(path):
            if not path:
                return {}
            if "system.yml" in path:
                return {}
            if "wine.yml" in path:
                return {"system": {"resolution": "800x600"}}
            if "rage.yml" in path:
                return {"system": {"resolution": "1680x1050"}, "runner": "wine"}
            return {}

        with patch("lutris.config.read_yaml_from_file") as yaml_reader:
            yaml_reader.side_effect = fake_yaml_reader
            wine_runner = runners.import_runner("wine")
            game_config = LutrisConfig(runner_slug="wine", game_config_id="rage")
            self.assertEqual(game_config.game_config_id, "rage")
            self.assertEqual(game_config.runner_slug, "wine")
            wine = wine_runner(game_config)
            self.assertEqual(wine.system_config.get("resolution"), "1680x1050")


class GetInstalledTest(DatabaseTester):
    def test_broken_runner_is_skipped(self):
        """A runner whose constructor raises is left out instead of failing the whole list."""
        from lutris.runners.libretro import libretro

        with (
            patch("lutris.runners.runner.Runner.is_installed", return_value=True),
            patch.object(libretro, "__init__", side_effect=ConnectionError("Read timed out.")),
            patch("lutris.runners.logger") as logger,
        ):
            installed = [runner.name for runner in runners.get_installed(sort=False)]
        self.assertNotIn("libretro", installed)
        self.assertIn("linux", installed)
        logger.exception.assert_called_once()


class SuppressionDefaultTest(DatabaseTester):
    """With no explicit 'suppressed' setting, externally-installed runners are hidden,
    except those that opt out with suppressed_by_default = False."""

    def is_suppressed(self, runner_name, runner_yaml=None):
        with (
            patch("lutris.config.read_yaml_from_file", return_value=runner_yaml or {}),
            patch("lutris.runners.runner.Runner.check_installed", return_value=True),
            patch("lutris.runners.runner.Runner.can_uninstall", return_value=False),
        ):
            return runners.import_runner(runner_name)().is_suppressed()

    def test_linux_is_visible_by_default(self):
        self.assertFalse(self.is_suppressed("linux"))

    def test_steam_is_visible_by_default_when_its_data_dir_exists(self):
        with patch("lutris.runners.steam.get_steam_dir", return_value="/home/user/.steam/steam/"):
            self.assertFalse(self.is_suppressed("steam"))

    def test_steam_is_suppressed_by_default_without_its_data_dir(self):
        """Inside a Lutris Flatpak, Steam's executable is xdg-open, so it always looks
        installed; only its data directory shows whether the user really has Steam."""
        with patch("lutris.runners.steam.get_steam_dir", return_value=None):
            self.assertTrue(self.is_suppressed("steam"))

    def test_external_emulator_is_suppressed_by_default(self):
        self.assertTrue(self.is_suppressed("dolphin"))

    def test_explicit_setting_overrides_default(self):
        self.assertTrue(self.is_suppressed("linux", {"linux": {"suppressed": True}}))
        self.assertFalse(self.is_suppressed("dolphin", {"dolphin": {"suppressed": False}}))

    def test_lutris_managed_runner_is_never_suppressed(self):
        with (
            patch("lutris.config.read_yaml_from_file", return_value={"dolphin": {"suppressed": True}}),
            patch("lutris.runners.runner.Runner.check_installed", return_value=True),
            patch("lutris.runners.runner.Runner.can_uninstall", return_value=True),
        ):
            self.assertFalse(runners.import_runner("dolphin")().is_suppressed())


class SuppressedRunnerInstalledForTest(DatabaseTester):
    """Suppression only hides a runner; an installer must still see that it is present,
    or it would download a runner the user already has."""

    def is_installed_for(self, runner_name):
        interpreter = MagicMock()
        interpreter.installer.script = {"game": {"core": "snes9x"}}
        runner_class = runners.import_runner(runner_name)
        with (
            patch("lutris.runners.runner.Runner.is_suppressed", return_value=True),
            patch.object(runner_class, "check_installed", return_value=True),
            patch("lutris.runners.wine.wine.get_installer_runner_version", return_value="lutris-7.2-2-x86_64"),
        ):
            return runner_class().is_installed_for(interpreter)

    def test_suppressed_runner_is_installed_for_an_installer(self):
        for runner_name in ("dolphin", "libretro", "wine"):
            with self.subTest(runner=runner_name):
                self.assertTrue(self.is_installed_for(runner_name))


class CanInstallTest(DatabaseTester):
    def test_runners_lutris_cannot_download_are_not_installable(self):
        for runner_name in ("flatpak", "linux", "steam"):
            with self.subTest(runner=runner_name):
                self.assertFalse(runners.import_runner(runner_name)().can_install())

    def test_downloadable_runner_is_installable(self):
        self.assertTrue(runners.import_runner("dolphin")().can_install())

    def test_installing_a_non_installable_runner_raises(self):
        for runner_name in ("flatpak", "linux", "steam"):
            with self.subTest(runner=runner_name):
                with self.assertRaises(runners.NonInstallableRunnerError):
                    runners.import_runner(runner_name)().install(MagicMock())
