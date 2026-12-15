import os
import tempfile
import unittest

from lutris.style_manager import _theme_lacks_variant


class ThemeLacksVariantTest(unittest.TestCase):
    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory()
        self.themes_dir = self._tempdir.name

    def tearDown(self):
        self._tempdir.cleanup()

    def make_theme(self, name, subdir, *files):
        path = os.path.join(self.themes_dir, name, subdir)
        os.makedirs(path)
        for file in files:
            with open(os.path.join(path, file), "w", encoding="utf-8") as f:
                f.write("")

    def lacks(self, theme):
        return _theme_lacks_variant(theme, "dark", search_dirs=[self.themes_dir])

    def test_gtk4_theme_without_dark_css_lacks_variant(self):
        self.make_theme("Adapta-Nokto", "gtk-4.0", "gtk.css")
        self.assertTrue(self.lacks("Adapta-Nokto"))

    def test_gtk4_theme_with_dark_css_has_variant(self):
        self.make_theme("adw-gtk3", "gtk-4.0", "gtk.css", "gtk-dark.css")
        self.assertFalse(self.lacks("adw-gtk3"))

    def test_dark_css_in_versioned_dir_counts(self):
        self.make_theme("Versioned", "gtk-4.0", "gtk.css")
        self.make_theme("Versioned", "gtk-4.16", "gtk.css", "gtk-dark.css")
        self.assertFalse(self.lacks("Versioned"))

    def test_gtk3_only_theme_does_not_lack_variant(self):
        self.make_theme("OldTheme", "gtk-3.0", "gtk.css")
        self.assertFalse(self.lacks("OldTheme"))

    def test_missing_theme_does_not_lack_variant(self):
        self.assertFalse(self.lacks("Adwaita"))
