from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from lutris.util.settings import SettingsIO


class TestSettingsIO(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config_file = Path(directory.name) / "lutris.conf"

    def test_values_can_contain_percent_signs(self):
        for value in ("user_category:100%", "/games/50% off", "%(home)s", "100%%"):
            with self.subTest(value=value):
                SettingsIO(str(self.config_file)).write_setting("key", value)
                self.assertEqual(SettingsIO(str(self.config_file)).read_setting("key"), value)
