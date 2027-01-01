"""Tests for finding Wine builds in WINE_DIR by version, with or without an architecture."""

import os
import tempfile
import unittest
from unittest.mock import patch

from lutris.util.linux import LINUX_SYSTEM
from lutris.util.wine import proton, wine
from lutris.util.wine.wine import (
    GE_PROTON_LATEST,
    find_wine_runner_dir_for_version,
    get_runner_files_dir_for_version,
    get_wine_path_for_version,
    normalize_wine_version,
)

ARCH = LINUX_SYSTEM.arch


class TestFindWineDirForVersion(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.wine_dir = os.path.join(temp_dir.name, "wine")
        os.makedirs(self.wine_dir)
        patcher = patch.object(wine, "WINE_DIR", self.wine_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_build(self, name):
        path = os.path.join(self.wine_dir, name)
        os.makedirs(os.path.join(path, "bin"))
        return path

    def test_version_without_architecture_finds_the_build(self):
        path = self.make_build(f"wine-staging-wow64-{ARCH}")
        self.assertEqual(find_wine_runner_dir_for_version("wine-staging-wow64"), path)

    def test_version_with_architecture_finds_the_build(self):
        path = self.make_build(f"wine-staging-wow64-{ARCH}")
        self.assertEqual(find_wine_runner_dir_for_version(f"wine-staging-wow64-{ARCH}"), path)

    def test_exact_name_is_preferred(self):
        exact = self.make_build("my-wine")
        self.make_build(f"my-wine-{ARCH}")
        self.assertEqual(find_wine_runner_dir_for_version("my-wine"), exact)

    def test_missing_version_is_none(self):
        self.make_build(f"wine-staging-wow64-{ARCH}")
        self.assertIsNone(find_wine_runner_dir_for_version("wine-staging"))

    def test_names_outside_wine_dir_are_rejected(self):
        os.makedirs(os.path.join(self.wine_dir, "sub", "dir"))
        for version in ("", ".", "..", "../wine", "sub/dir", "/"):
            with self.subTest(version=version):
                self.assertIsNone(find_wine_runner_dir_for_version(version))

    def test_wine_path_for_version_without_architecture(self):
        path = self.make_build(f"wine-staging-wow64-{ARCH}")
        self.assertEqual(get_wine_path_for_version("wine-staging-wow64"), os.path.join(path, "bin/wine"))
        self.assertEqual(get_runner_files_dir_for_version("wine-staging-wow64"), path)

    def test_wine_path_for_missing_version_is_unchanged(self):
        expected = os.path.join(self.wine_dir, "wine-staging", "bin/wine")
        self.assertEqual(get_wine_path_for_version("wine-staging"), expected)


class TestNormalizeWineVersion(unittest.TestCase):
    def test_wine_dir_version_gets_an_architecture(self):
        self.assertEqual(normalize_wine_version("lutris-7.2-2"), f"lutris-7.2-2-{ARCH}")

    def test_version_with_an_architecture_is_kept(self):
        self.assertEqual(normalize_wine_version("lutris-7.2-2-i386"), "lutris-7.2-2-i386")

    def test_names_without_an_architecture_are_kept(self):
        for version in ("system", "winehq-staging", "custom", GE_PROTON_LATEST, "GE-Proton11-7"):
            with self.subTest(version=version):
                self.assertEqual(normalize_wine_version(version), version)

    @patch.object(proton, "is_proton_version", side_effect=lambda v: v == "Proton - Experimental")
    def test_proton_version_is_kept(self, _is_proton_version):
        self.assertEqual(normalize_wine_version("Proton - Experimental"), "Proton - Experimental")

    def test_empty_version_is_empty(self):
        self.assertEqual(normalize_wine_version(None), "")
        self.assertEqual(normalize_wine_version(""), "")


class TestDetectPrefixArchitecture(unittest.TestCase):
    def test_existing_32_bit_prefix_with_64_bit_wine(self):
        with tempfile.TemporaryDirectory() as prefix:
            with open(os.path.join(prefix, "system.reg"), "w", encoding="utf-8") as registry:
                registry.write("WINE REGISTRY Version 2\n#arch=win32\n")
            with patch.object(wine.system, "path_exists", return_value=True):
                self.assertEqual(wine.detect_arch(prefix, "/opt/wine/bin/wine"), "win32")

    def test_missing_prefix_with_64_bit_wine(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(wine.system, "path_exists", return_value=True):
                self.assertEqual(wine.detect_arch(os.path.join(root, "missing"), "/opt/wine/bin/wine"), "win64")
