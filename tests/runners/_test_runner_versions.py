import json
import os
import shutil
import tarfile
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris import settings
from lutris.api import has_version_architecture, parse_version_architecture
from lutris.gui.dialogs.delegates import InstallUIDelegate
from lutris.runners import RunnerInstallationError
from lutris.runners.runner import INSTALL_FILE_LIST, LEGACY_BACKUP_SUFFIX, Runner
from lutris.runtime import IGNORED_RUNNER_UPDATES_SECTION, RuntimeUpdater
from lutris.util.steam_runtime import Runtime
from lutris.util.test_config import setup_test_environment

setup_test_environment()

RUNNER_NAME = "fakerunner"
EXECUTABLE = "bin/fake"
ARCH = "x86_64"
OLD_VERSION = "1.0"
NEW_VERSION = "2.0"
USER_FILE = "saves/slot1.sav"
UMU_PATH = "/usr/bin/umu-run"
MIGRATED_FOLDER = "saves"


class fakerunner(Runner):  # pylint: disable=invalid-name
    """Runners coded as classes are named after their class, and give
    their executable relative to the runners directory."""

    human_name = "Fake Runner"
    runner_executable = os.path.join(RUNNER_NAME, EXECUTABLE)
    user_files_dir = ""

    def get_legacy_user_files(self):
        return {MIGRATED_FOLDER: os.path.join(self.user_files_dir, MIGRATED_FOLDER)} if self.user_files_dir else {}


class ArchiveDelegate(InstallUIDelegate):
    """Provides a locally made runner archive instead of downloading one"""

    def __init__(self, archive_path):
        self.archive_path = archive_path

    def download_install_file(self, url, destination):
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copy(self.archive_path, destination)
        return True


def get_version_info(version, runtime=Runtime.STEAMRT4):
    return {
        "name": RUNNER_NAME,
        "version": version,
        "architecture": ARCH,
        "url": f"https://example.com/{RUNNER_NAME}-{version}-{ARCH}.tar.gz",
        "runtime": runtime.value,
    }


class TestVersionArchitecture(TestCase):
    def test_known_architectures_are_recognized(self):
        self.assertEqual(parse_version_architecture("2.0-x86_64"), ("2.0", "x86_64"))
        self.assertEqual(parse_version_architecture("2.0-i386"), ("2.0", "i386"))
        self.assertEqual(parse_version_architecture("2.0-aarch64"), ("2.0", "aarch64"))

    def test_other_names_have_no_architecture(self):
        self.assertFalse(has_version_architecture("bin"))
        self.assertFalse(has_version_architecture("x86_64"))


class TestRunnerVersions(TestCase):
    def setUp(self):
        self.runner_dir = tempfile.mkdtemp()
        self.cache_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.runner_dir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.cache_dir, ignore_errors=True)
        for setting, value in (("RUNNER_DIR", self.runner_dir), ("CACHE_DIR", self.cache_dir)):
            setting_patch = patch.object(settings, setting, value)
            setting_patch.start()
            self.addCleanup(setting_patch.stop)
        self.default_version_info = None
        cache_patch = patch(
            "lutris.runners.runner.get_runner_version_from_cache",
            side_effect=lambda _name, _version: self.default_version_info,
        )
        cache_patch.start()
        self.addCleanup(cache_patch.stop)
        api_patch = patch(
            "lutris.runners.runner.get_default_runner_version_info",
            side_effect=lambda _name, _version=None: self.default_version_info,
        )
        api_patch.start()
        self.addCleanup(api_patch.stop)
        self.runner = fakerunner()
        self.runner_path = os.path.join(self.runner_dir, RUNNER_NAME)

    def make_file(self, *path_parts):
        path = os.path.join(self.runner_path, *path_parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fake_file:
            fake_file.write("fake")
        return path

    def make_legacy_install(self):
        self.make_file(USER_FILE)
        return self.make_file(EXECUTABLE)

    def make_versioned_install(self, version):
        return self.make_file(f"{version}-{ARCH}", EXECUTABLE)

    def make_archive(self, version, extra_files=None):
        """Create a runner archive laid out like the ones from the build scripts,
        with the runner name as its top level folder."""
        source_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, source_dir, ignore_errors=True)
        executable = os.path.join(source_dir, RUNNER_NAME, EXECUTABLE)
        os.makedirs(os.path.dirname(executable))
        with open(executable, "w", encoding="utf-8") as fake_file:
            fake_file.write(version)
        for name, content in (extra_files or {}).items():
            with open(os.path.join(source_dir, RUNNER_NAME, name), "w", encoding="utf-8") as extra_file:
                extra_file.write(content)
        archive_path = os.path.join(source_dir, f"{RUNNER_NAME}-{version}-{ARCH}.tar.gz")
        with tarfile.open(archive_path, "w:gz") as archive:
            archive.add(os.path.join(source_dir, RUNNER_NAME), arcname=RUNNER_NAME)
        return archive_path

    def get_backups(self):
        return [name for name in os.listdir(self.runner_dir) if name.startswith(RUNNER_NAME + LEGACY_BACKUP_SUFFIX)]

    def test_legacy_install_is_found(self):
        executable = self.make_legacy_install()
        self.assertEqual(self.runner.get_installed_versions(), [])
        self.assertTrue(self.runner.has_legacy_install())
        self.assertEqual(self.runner.get_executable(), executable)

    def test_versioned_install_is_preferred_over_legacy(self):
        self.make_legacy_install()
        executable = self.make_versioned_install(NEW_VERSION)
        self.assertEqual(self.runner.get_installed_versions(), [f"{NEW_VERSION}-{ARCH}"])
        self.assertEqual(self.runner.get_executable(), executable)

    def test_most_recent_version_is_used_without_a_default(self):
        self.make_versioned_install("1.9")
        executable = self.make_versioned_install("1.10")
        self.assertEqual(self.runner.get_executable(), executable)

    def test_default_version_is_used_when_installed(self):
        executable = self.make_versioned_install(OLD_VERSION)
        self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(OLD_VERSION)
        self.assertEqual(self.runner.get_executable(), executable)

    def test_legacy_installs_run_on_the_host(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        with patch("lutris.runners.runner.is_runtime_available", return_value=True):
            self.assertEqual(self.runner.get_runtime(), Runtime.HOST)

    def test_versioned_installs_run_in_the_runtime_of_their_build(self):
        self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)
        with patch("lutris.runners.runner.is_runtime_available", return_value=True):
            self.assertEqual(self.runner.get_runtime(), Runtime.STEAMRT4)
            self.assertFalse(self.runner.use_runtime())

    def run_alone(self):
        with (
            patch.object(fakerunner, "runnable_alone", True),
            patch("lutris.runners.runner.is_runtime_available", return_value=True),
            patch("lutris.util.wine.proton.get_umu_path", return_value=UMU_PATH),
            patch("lutris.runners.runner.MonitoredCommand") as monitored_command,
        ):
            self.runner.run(InstallUIDelegate())
        (command,), kwargs = monitored_command.call_args
        return command, kwargs["env"]

    def test_versioned_installs_run_alone_in_the_runtime_of_their_build(self):
        executable = self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)
        command, env = self.run_alone()
        self.assertEqual(command, [UMU_PATH, executable])
        self.assertIn("GAMEID", env)

    def test_legacy_installs_run_alone_on_the_host(self):
        executable = self.make_legacy_install()
        command, env = self.run_alone()
        self.assertEqual(command, [executable])
        self.assertNotIn("GAMEID", env)

    def test_host_build_of_the_same_version_does_not_apply_to_versioned_installs(self):
        self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION, runtime=Runtime.HOST)
        with patch("lutris.runners.runner.is_runtime_available", return_value=True):
            self.assertEqual(self.runner.get_runtime(), Runtime.STEAMRT4)

    def test_runners_can_state_the_runtime_of_their_builds(self):
        self.make_versioned_install(NEW_VERSION)
        with (
            patch.object(fakerunner, "versioned_build_runtime", Runtime.STEAMRT3),
            patch("lutris.runners.runner.is_runtime_available", return_value=True),
        ):
            self.assertEqual(self.runner.get_runtime(), Runtime.STEAMRT3)

    def test_versioned_installs_run_on_the_host_without_umu(self):
        self.make_versioned_install(NEW_VERSION)
        with patch("lutris.runners.runner.is_runtime_available", return_value=False):
            self.assertEqual(self.runner.get_runtime(), Runtime.HOST)

    def test_configured_runtime_overrides_the_build_runtime(self):
        self.make_versioned_install(NEW_VERSION)
        with patch("lutris.runners.runner.is_runtime_available", return_value=True):
            for runtime in (Runtime.HOST, Runtime.SCOUT):
                with patch.dict(self.runner.system_config, {"runtime": runtime.value}):
                    self.assertEqual(self.runner.get_runtime(), runtime)

    def test_unknown_configured_runtime_falls_back_to_the_build_runtime(self):
        self.make_legacy_install()
        with patch.dict(self.runner.system_config, {"runtime": "steamrt9"}):
            self.assertEqual(self.runner.get_runtime(), Runtime.HOST)

    def test_no_update_when_runner_is_not_installed(self):
        self.default_version_info = get_version_info(NEW_VERSION)
        self.assertIsNone(self.runner.get_available_update())

    def test_no_update_to_host_builds(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION, runtime=Runtime.HOST)
        self.assertIsNone(self.runner.get_available_update())

    def test_host_builds_without_runtime_are_not_versioned(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        del self.default_version_info["runtime"]
        self.assertIsNone(self.runner.get_available_update())

    def test_no_update_when_default_is_installed(self):
        self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)
        self.assertIsNone(self.runner.get_available_update())

    def test_update_is_available_for_legacy_and_older_installs(self):
        self.default_version_info = get_version_info(NEW_VERSION)
        self.make_versioned_install(OLD_VERSION)
        self.assertEqual(self.runner.get_available_update(), self.default_version_info)
        shutil.rmtree(self.runner_path)
        self.make_legacy_install()
        self.assertEqual(self.runner.get_available_update(), self.default_version_info)

    def test_update_backs_up_the_legacy_install(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)

        backup_path = self.runner.update(ArchiveDelegate(self.make_archive(NEW_VERSION)))

        new_executable = os.path.join(self.runner_path, f"{NEW_VERSION}-{ARCH}", EXECUTABLE)
        self.assertEqual(self.runner.get_executable(), new_executable)
        self.assertTrue(os.access(new_executable, os.X_OK))
        self.assertEqual(os.listdir(self.runner_path), [f"{NEW_VERSION}-{ARCH}"])
        self.assertEqual([os.path.join(self.runner_dir, name) for name in self.get_backups()], [backup_path])
        self.assertTrue(os.path.isfile(os.path.join(backup_path, USER_FILE)))
        self.assertTrue(os.path.isfile(os.path.join(backup_path, EXECUTABLE)))
        self.assertIsNone(self.runner.get_available_update())

    def use_user_files_dir(self):
        self.runner.user_files_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.runner.user_files_dir, ignore_errors=True)
        return os.path.join(self.runner.user_files_dir, USER_FILE)

    def test_update_moves_user_files_out_of_the_legacy_install(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        migrated_file = self.use_user_files_dir()

        with patch("lutris.runners.runner.system.remove_folder"):
            backup_path = self.runner.update(ArchiveDelegate(self.make_archive(NEW_VERSION)), backup_legacy=False)

        self.assertIsNone(backup_path)
        self.assertTrue(os.path.isfile(migrated_file))
        self.assertEqual(os.listdir(self.runner_path), [f"{NEW_VERSION}-{ARCH}"])

    def test_uninstall_moves_user_files_out_of_the_legacy_install(self):
        self.make_legacy_install()
        migrated_file = self.use_user_files_dir()

        with patch("lutris.runners.runner.system.remove_folder") as remove_folder:
            self.runner.uninstall()

        remove_folder.assert_called_once()
        self.assertTrue(os.path.isfile(migrated_file))
        self.assertFalse(os.path.exists(os.path.join(self.runner_path, USER_FILE)))

    def test_files_changed_since_install_are_found(self):
        """Builds are deleted on updates and uninstalls, so runners mustn't keep files in them."""
        self.default_version_info = get_version_info(NEW_VERSION)
        self.runner.install(ArchiveDelegate(self.make_archive(NEW_VERSION)), version=NEW_VERSION)
        build_dir = self.runner.get_build_dirs()[0]
        self.assertEqual(sorted(os.listdir(build_dir)), [INSTALL_FILE_LIST, "bin"])
        self.assertEqual(self.runner.get_files_changed_since_install(build_dir), [])

        self.make_file(f"{NEW_VERSION}-{ARCH}", USER_FILE)

        self.assertEqual(self.runner.get_files_changed_since_install(build_dir), [USER_FILE])
        with (
            patch("lutris.runners.runner.system.remove_folder"),
            patch("lutris.runners.runner.logger.warning") as warning,
        ):
            self.runner.uninstall()
        self.assertIn(USER_FILE, warning.call_args.args)

    def test_file_list_of_the_build_is_kept(self):
        """Builds can come with the list of their files, made where they were built."""
        self.default_version_info = get_version_info(NEW_VERSION)
        file_list = {"install": {"files": [{"file": EXECUTABLE, "size": len(NEW_VERSION)}]}}
        archive = self.make_archive(NEW_VERSION, extra_files={INSTALL_FILE_LIST: json.dumps(file_list)})
        self.runner.install(ArchiveDelegate(archive), version=NEW_VERSION)
        build_dir = self.runner.get_build_dirs()[0]

        with open(os.path.join(build_dir, INSTALL_FILE_LIST), encoding="utf-8") as file_list_file:
            self.assertEqual(json.load(file_list_file), file_list)
        self.assertEqual(self.runner.get_files_changed_since_install(build_dir), [])
        self.make_file(f"{NEW_VERSION}-{ARCH}", USER_FILE)
        self.make_file(f"{NEW_VERSION}-{ARCH}", EXECUTABLE)
        self.assertEqual(self.runner.get_files_changed_since_install(build_dir), [EXECUTABLE, USER_FILE])

    def test_builds_without_a_file_list_have_no_known_changes(self):
        self.make_versioned_install(OLD_VERSION)
        self.assertEqual(self.runner.get_files_changed_since_install(self.runner.get_build_dirs()[0]), [])

    def test_build_dir_is_the_folder_of_the_build_in_use(self):
        self.assertIsNone(self.runner.get_build_dir())
        self.make_legacy_install()
        self.assertEqual(self.runner.get_build_dir(), os.path.join(self.runner_path, "bin"))
        self.make_versioned_install(NEW_VERSION)
        self.assertEqual(self.runner.get_build_dir(), os.path.join(self.runner_path, f"{NEW_VERSION}-{ARCH}", "bin"))

    def test_update_without_backup_trashes_the_legacy_install(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)

        with patch("lutris.runners.runner.system.remove_folder") as remove_folder:
            backup_path = self.runner.update(ArchiveDelegate(self.make_archive(NEW_VERSION)), backup_legacy=False)

        self.assertIsNone(backup_path)
        self.assertEqual(os.listdir(self.runner_path), [f"{NEW_VERSION}-{ARCH}"])
        (trashed_path,), _kwargs = remove_folder.call_args
        self.assertTrue(os.path.isfile(os.path.join(trashed_path, USER_FILE)))

    def test_update_keeps_older_versioned_installs(self):
        self.make_versioned_install(OLD_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)

        backup_path = self.runner.update(ArchiveDelegate(self.make_archive(NEW_VERSION)))

        self.assertIsNone(backup_path)
        self.assertEqual(self.get_backups(), [])
        self.assertEqual(self.runner.get_installed_versions(), [f"{OLD_VERSION}-{ARCH}", f"{NEW_VERSION}-{ARCH}"])

    def test_legacy_install_is_kept_when_the_download_is_cancelled(self):
        executable = self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)

        class CancellingDelegate(InstallUIDelegate):
            def download_install_file(self, url, destination):
                return False

        with self.assertRaises(RunnerInstallationError):
            self.runner.update(CancellingDelegate())

        self.assertEqual(self.runner.get_executable(), executable)
        self.assertEqual(self.get_backups(), [])


class TestRunnerUpdater(TestRunnerVersions):
    def setUp(self):
        super().setUp()
        self.ignored_versions = {}

        def read_setting(key, default="", section="lutris"):
            self.assertEqual(section, IGNORED_RUNNER_UPDATES_SECTION)
            return self.ignored_versions.get(key, default)

        def write_setting(key, value, section="lutris"):
            self.assertEqual(section, IGNORED_RUNNER_UPDATES_SECTION)
            self.ignored_versions[key] = value

        for name, function in (("read_setting", read_setting), ("write_setting", write_setting)):
            setting_patch = patch.object(settings, name, function)
            setting_patch.start()
            self.addCleanup(setting_patch.stop)

        installed_patch = patch("lutris.runners.get_installed", side_effect=lambda: [self.runner])
        installed_patch.start()
        self.addCleanup(installed_patch.stop)
        self.runtime_updater = RuntimeUpdater.__new__(RuntimeUpdater)
        self.runtime_updater.runtime_versions = {"runners": {}}

    def test_legacy_installs_need_confirmation(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        (updater,) = self.runtime_updater.create_runner_updaters()
        self.assertTrue(updater.replaces_legacy_install)
        self.assertEqual(updater.version, f"{NEW_VERSION}-{ARCH}")

    def test_versioned_installs_update_without_confirmation(self):
        self.make_versioned_install(OLD_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)
        (updater,) = self.runtime_updater.create_runner_updaters()
        self.assertFalse(updater.replaces_legacy_install)

    def test_up_to_date_runners_have_no_updater(self):
        self.make_versioned_install(NEW_VERSION)
        self.default_version_info = get_version_info(NEW_VERSION)
        self.assertEqual(self.runtime_updater.create_runner_updaters(), [])

    def test_ignored_updates_are_offered_again_for_newer_builds(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        (updater,) = self.runtime_updater.create_runner_updaters()
        updater.ignore()

        self.assertEqual(self.runtime_updater.create_runner_updaters(), [])
        self.assertEqual(len(self.runtime_updater.create_runner_updaters(include_ignored=True)), 1)
        self.default_version_info = get_version_info("3.0")
        self.assertEqual(len(self.runtime_updater.create_runner_updaters()), 1)

    def test_updater_installs_the_update(self):
        self.make_legacy_install()
        self.default_version_info = get_version_info(NEW_VERSION)
        (updater,) = self.runtime_updater.create_runner_updaters()
        archive_path = self.make_archive(NEW_VERSION)

        with patch("lutris.gui.dialogs.delegates.InstallUIDelegate", lambda: ArchiveDelegate(archive_path)):
            updater.install_update(self.runtime_updater)

        self.assertTrue(updater.get_progress().has_ended)
        self.assertEqual(self.runner.get_installed_versions(), [f"{NEW_VERSION}-{ARCH}"])
        self.assertEqual(len(self.get_backups()), 1)
