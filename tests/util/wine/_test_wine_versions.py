"""Tests for the list of Wine versions offered in the Wine version dropdown."""

import unittest
from unittest.mock import patch

from lutris.exceptions import MissingExecutableError
from lutris.util.wine import proton, wine
from lutris.util.wine.wine import GE_PROTON_LATEST, get_installed_wine_versions

PROTON_VERSIONS = ["GE-Proton10-25", "GE-Proton10-9", "GE-Proton9-27"]
LUTRIS_VERSIONS = ["wine-ge-8-26-x86_64", "lutris-7.2-2-x86_64", "lutris-GE-Proton8-26-x86_64"]
SYSTEM_VERSIONS = ["winehq-staging", "system"]


class TestInstalledWineVersions(unittest.TestCase):
    def get_versions(self, proton_versions, lutris_versions, system_versions):
        get_installed_wine_versions.cache_clear()
        try:
            with (
                patch.object(proton, "list_proton_versions", return_value=proton_versions),
                patch.object(wine, "list_lutris_wine_versions", return_value=lutris_versions),
                patch.object(wine, "list_system_wine_versions", return_value=system_versions),
            ):
                return get_installed_wine_versions()
        finally:
            get_installed_wine_versions.cache_clear()

    def test_versions_keep_their_presentation_order(self):
        versions = self.get_versions(PROTON_VERSIONS, LUTRIS_VERSIONS, SYSTEM_VERSIONS)
        self.assertEqual(versions, [GE_PROTON_LATEST, *PROTON_VERSIONS, *LUTRIS_VERSIONS, *SYSTEM_VERSIONS])

    def test_duplicates_are_listed_once_where_first_seen(self):
        versions = self.get_versions(["GE-Proton10-25"], ["GE-Proton10-25", "lutris-7.2-2-x86_64"], [])
        self.assertEqual(versions, [GE_PROTON_LATEST, "GE-Proton10-25", "lutris-7.2-2-x86_64"])


class TestRefreshWineVersionCache(unittest.TestCase):
    def setUp(self):
        self.proton_versions = {"GE-Proton10-25": "/steam/GE-Proton10-25"}
        self.umu_path = "/usr/bin/umu-run"
        patchers = [
            patch.object(proton.get_umu_path, "function", side_effect=self.get_umu_path),
            patch.object(proton.get_proton_versions, "function", side_effect=lambda: dict(self.proton_versions)),
            patch.object(wine, "list_lutris_wine_versions", return_value=[]),
            patch.object(wine, "list_system_wine_versions", return_value=[]),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(wine.clear_wine_version_cache)
        wine.clear_wine_version_cache()

    def get_umu_path(self):
        if not self.umu_path:
            raise MissingExecutableError("Install umu to use Proton")
        return self.umu_path

    def test_first_refresh_fills_the_cache(self):
        self.assertFalse(wine.are_wine_versions_cached())
        self.assertTrue(wine.refresh_wine_version_cache())
        self.assertTrue(wine.are_wine_versions_cached())
        self.assertEqual(get_installed_wine_versions(), [GE_PROTON_LATEST, "GE-Proton10-25"])

    def test_refresh_reports_whether_versions_changed(self):
        wine.refresh_wine_version_cache()
        self.assertFalse(wine.refresh_wine_version_cache())

        self.proton_versions["GE-Proton10-26"] = "/steam/GE-Proton10-26"
        self.assertEqual(get_installed_wine_versions(), [GE_PROTON_LATEST, "GE-Proton10-25"])
        self.assertTrue(wine.refresh_wine_version_cache())
        self.assertEqual(get_installed_wine_versions(), [GE_PROTON_LATEST, "GE-Proton10-26", "GE-Proton10-25"])
        self.assertTrue(proton.is_proton_version("GE-Proton10-26"))

    def test_refresh_copes_with_missing_umu(self):
        self.umu_path = None
        self.assertTrue(wine.refresh_wine_version_cache())
        self.assertTrue(wine.are_wine_versions_cached())
