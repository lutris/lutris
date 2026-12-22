"""Tests for reading the permissions of a Flatpak app"""

from unittest import TestCase
from unittest.mock import patch

from lutris.util import flatpak

PERMISSIONS = """[Context]
shared=network;ipc;
sockets=x11;wayland;pulseaudio;
unset-environment=TZ;STEAM_RUNTIME;

[Session Bus Policy]
org.freedesktop.Notifications=talk
%s

[Environment]
ALSA_CONFIG_PATH=100%%
"""


class TestCanRunHostCommands(TestCase):
    def check(self, output):
        with (
            patch.object(flatpak, "is_installed", return_value=True),
            patch.object(flatpak, "get_command", return_value=["flatpak"]),
            patch.object(flatpak, "read_process_output", return_value=output),
        ):
            return flatpak.can_run_host_commands("com.valvesoftware.Steam")

    def test_policies(self):
        for policy, expected in (
            ("", False),
            ("org.freedesktop.Flatpak=talk", True),
            ("org.freedesktop.Flatpak=own", True),
            ("org.freedesktop.Flatpak=none", False),
            ("org.freedesktop.Flatpak.Other=talk", False),
            ("org.freedesktop.*=talk", True),
            ("org.freedesktop.*=talk\norg.freedesktop.Flatpak=none", False),
        ):
            with self.subTest(policy):
                self.assertIs(self.check(PERMISSIONS % policy), expected)

    def test_access_to_the_entire_bus(self):
        self.assertIs(self.check("[Context]\nsockets=x11;session-bus;\n"), True)

    def test_unknown(self):
        self.assertIsNone(self.check(""))  # not installed
        self.assertIsNone(self.check("garbage"))
