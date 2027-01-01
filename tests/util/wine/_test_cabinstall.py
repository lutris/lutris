"""Tests for installing DLLs from a Windows cab file into a prefix."""

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from lutris.util.wine.cabinstall import CabInstaller


class TestInstallDll(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.prefix = os.path.join(temp_dir.name, "prefix")
        self.system32 = os.path.join(self.prefix, "drive_c", "windows", "system32")
        os.makedirs(self.system32)
        self.cab_dll = os.path.join(temp_dir.name, "mf.dll")
        with open(self.cab_dll, "w", encoding="utf-8") as dll:
            dll.write("from the cab")
        # Proton links a new prefix's DLLs to its own
        self.proton_dll = os.path.join(temp_dir.name, "proton", "mf.dll")
        os.makedirs(os.path.dirname(self.proton_dll))
        with open(self.proton_dll, "w", encoding="utf-8") as dll:
            dll.write("Proton's own")

        os.symlink(self.proton_dll, os.path.join(self.system32, "mf.dll"))

    def install_dll(self):
        cab_installer = CabInstaller(self.prefix, arch="win64")
        self.addCleanup(cab_installer.cleanup)
        with patch.object(CabInstaller, "get_arch_from_dll", return_value="win64"):
            cab_installer.install_dll(self.cab_dll)

    def read(self, path):
        with open(path, encoding="utf-8") as dll:
            return dll.read()

    def test_link_to_protons_dll_is_replaced_and_protons_copy_kept(self):
        self.install_dll()
        installed = os.path.join(self.system32, "mf.dll")
        self.assertFalse(os.path.islink(installed))
        self.assertEqual(self.read(installed), "from the cab")
        self.assertEqual(self.read(self.proton_dll), "Proton's own")


class TestCabInstallerArchitecture(TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.prefix = temp_dir.name

    def make_installer(self, **kwargs):
        installer = CabInstaller(self.prefix, **kwargs)
        self.addCleanup(installer.cleanup)
        return installer

    def test_existing_prefix_takes_precedence(self):
        with open(os.path.join(self.prefix, "system.reg"), "w", encoding="utf-8") as registry:
            registry.write("WINE REGISTRY Version 2\n#arch=win32\n")
        with patch("lutris.util.wine.wine.system.path_exists", return_value=True):
            installer = self.make_installer(wine_path="/opt/wine/bin/wine")
        self.assertEqual(installer.winearch, "win32")

    def test_missing_registry_uses_supplied_wine(self):
        with (
            patch("lutris.util.wine.wine.WINE_DEFAULT_ARCH", "win32"),
            patch("lutris.util.wine.wine.system.path_exists", return_value=True),
        ):
            installer = self.make_installer(wine_path="/opt/wine/bin/wine")
        self.assertEqual(installer.winearch, "win64")

    def test_explicit_architecture_is_preserved(self):
        with patch("lutris.util.wine.cabinstall.detect_arch") as detect:
            installer = self.make_installer(arch="win32")
        self.assertEqual(installer.winearch, "win32")
        detect.assert_not_called()
