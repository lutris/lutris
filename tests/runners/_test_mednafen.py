from unittest import TestCase
from unittest.mock import patch

from lutris.runners.mednafen import mednafen
from lutris.util.test_config import setup_test_environment

setup_test_environment()

MEDNAFEN_OUTPUT = """Starting Mednafen 1.32.1
Initializing joysticks...
 Joystick 0 - Xbox Wireless Controller - Unique ID: 0x0005045e02fd0000
Loading dummy...
"""


class FindJoysticksTest(TestCase):
    def test_suppressed_mednafen_still_finds_joysticks(self):
        """Suppression only hides the runner; its games still get their controllers mapped."""
        with (
            patch.object(mednafen, "is_suppressed", return_value=True),
            patch.object(mednafen, "check_installed", return_value=True),
            patch.object(mednafen, "get_executable", return_value="/usr/bin/mednafen"),
            patch("lutris.runners.mednafen.subprocess.Popen") as popen,
        ):
            popen.return_value.__enter__.return_value.communicate.return_value = (MEDNAFEN_OUTPUT, "")
            self.assertEqual(mednafen().find_joysticks(), ["0x0005045e02fd0000"])
