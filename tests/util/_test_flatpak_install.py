import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lutris.util.flatpak_install import stage_bundle


class TestFlatpakBundleStaging(unittest.TestCase):
    def test_native_install_uses_original_path(self):
        bundle = Path("/tmp/game.flatpak")
        with patch("lutris.util.flatpak.is_sandboxed", return_value=False):
            self.assertEqual(stage_bundle(bundle), (bundle, ""))

    def test_sandboxed_install_stages_bundle_in_shared_cache(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as source:
            bundle = Path(source) / "engine.flatpak"
            bundle.write_bytes(b"bundle")
            with (
                patch("lutris.util.flatpak.is_sandboxed", return_value=True),
                patch("lutris.util.flatpak_install.Path.home", return_value=Path(home)),
                patch.dict("os.environ", {"FLATPAK_ID": "net.lutris.Lutris"}),
            ):
                staged, directory = stage_bundle(bundle)
            self.assertEqual(staged.read_bytes(), b"bundle")
            self.assertIn(".var/app/net.lutris.Lutris/cache/lutris/flatpak-install", str(staged))
            self.assertTrue(directory)


if __name__ == "__main__":
    unittest.main()
