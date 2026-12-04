import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.migrations import migrate_sidebar_visibility
from lutris.util.test_config import setup_test_environment
from lutris.util.yaml import read_yaml_from_file, write_yaml_to_file

setup_test_environment()

# Runners the tests pretend are installed outside of Lutris
EXTERNAL_RUNNERS = {"steam", "dolphin"}


class MigrateSidebarVisibilityTest(TestCase):
    def setUp(self):
        self.runners_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.runners_dir.cleanup)
        for patcher in (
            patch("lutris.settings.RUNNERS_CONFIG_DIR", self.runners_dir.name),
            patch.object(migrate_sidebar_visibility, "_can_suppress", side_effect=EXTERNAL_RUNNERS.__contains__),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def migrate(self, runner_name, runner_config):
        path = os.path.join(self.runners_dir.name, runner_name + ".yml")
        write_yaml_to_file({runner_name: runner_config}, filepath=path)
        migrate_sidebar_visibility.migrate()
        return read_yaml_from_file(path)[runner_name]

    def test_hidden_external_runner_becomes_suppressed(self):
        self.assertEqual(self.migrate("steam", {"visible_in_side_panel": False}), {"suppressed": True})

    def test_visible_external_runner_overrides_the_default(self):
        self.assertEqual(self.migrate("dolphin", {"visible_in_side_panel": True}), {"suppressed": False})

    def test_lutris_managed_runner_just_loses_the_key(self):
        config = self.migrate("wine", {"visible_in_side_panel": False, "version": "wine-ge-8-26"})
        self.assertEqual(config, {"version": "wine-ge-8-26"})

    def test_explicit_suppressed_setting_is_kept(self):
        config = self.migrate("steam", {"visible_in_side_panel": False, "suppressed": False})
        self.assertEqual(config, {"suppressed": False})


class CanSuppressTest(TestCase):
    def test_unknown_runner_cannot_be_suppressed(self):
        self.assertFalse(migrate_sidebar_visibility._can_suppress("no_such_runner"))
