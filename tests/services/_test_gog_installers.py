import json
import unittest
from unittest.mock import patch

from lutris.services.gog import GOGService
from lutris.util.http import HTTPError


def make_db_game(windows=True, linux=False):
    details = {"slug": "atlantis", "worksOn": {"Windows": windows, "Linux": linux, "Mac": False}}
    return {"appid": "1207666293", "name": "Fate of Atlantis", "details": json.dumps(details)}


class TestScummvmInstallers(unittest.TestCase):
    """The ScummVM runner is offered first for the games that come with GOG's ScummVM."""

    def get_installers(self, uses_scummvm, **platforms):
        with (
            patch("lutris.services.gog.uses_gog_scummvm", return_value=uses_scummvm) as check,
            patch.object(GOGService, "uses_dosbox", return_value=False),
        ):
            installers = GOGService().generate_installers(make_db_game(**platforms))
        return installers, check

    def test_scummvm_comes_first(self):
        installers, _check = self.get_installers(True)
        self.assertEqual([installer["runner"] for installer in installers], ["scummvm", "wine", "wine"])
        step = installers[0]["script"]["installer"][0]["gogdl_setup"]
        self.assertEqual(step["platform"], "windows")
        self.assertNotIn("prefix", installers[0]["script"]["game"])
        # The installer window picks the chosen script by version, so they must differ
        self.assertEqual(len({installer["version"] for installer in installers}), 3)

    def test_other_games_get_no_scummvm_installer(self):
        installers, _check = self.get_installers(False)
        self.assertEqual([installer["runner"] for installer in installers], ["wine", "wine"])
        self.assertEqual([installer["version"] for installer in installers], ["GOG", "GOG (offline installer)"])

    def test_linux_games_are_not_checked(self):
        installers, check = self.get_installers(True, windows=False, linux=True)
        check.assert_not_called()
        self.assertEqual([installer["runner"] for installer in installers], ["linux", "linux"])


class TestDosboxInstallers(unittest.TestCase):
    """The DOSBox runner is offered first for the games GOG runs in DOSBox."""

    def get_installers(self, uses_dosbox, **platforms):
        with (
            patch("lutris.services.gog.uses_gog_scummvm", return_value=False),
            patch.object(GOGService, "uses_dosbox", return_value=uses_dosbox) as check,
        ):
            installers = GOGService().generate_installers(make_db_game(**platforms))
        return installers, check

    def test_dosbox_comes_first(self):
        installers, _check = self.get_installers(True)
        self.assertEqual([installer["runner"] for installer in installers], ["dosbox", "wine", "wine"])
        step = installers[0]["script"]["installer"][0]["gogdl_setup"]
        self.assertEqual(step["platform"], "windows")
        self.assertNotIn("prefix", installers[0]["script"]["game"])
        self.assertEqual(len({installer["version"] for installer in installers}), 3)

    def test_other_games_get_no_dosbox_installer(self):
        installers, _check = self.get_installers(False)
        self.assertEqual([installer["runner"] for installer in installers], ["wine", "wine"])

    def test_linux_games_are_not_checked(self):
        installers, check = self.get_installers(True, windows=False, linux=True)
        check.assert_not_called()
        self.assertEqual([installer["runner"] for installer in installers], ["linux", "linux"])


class TestUsesDosbox(unittest.TestCase):
    """GOG's store says which games GOG runs in DOSBox."""

    def check(self, response):
        def make_request(url):
            self.assertEqual(url, "https://api.gog.com/v2/games/1")
            if isinstance(response, Exception):
                raise response
            return response

        with patch.object(GOGService, "make_request", side_effect=make_request):
            return GOGService().uses_dosbox("1")

    def test_dosbox_game(self):
        self.assertTrue(self.check({"isUsingDosBox": True}))

    def test_other_game(self):
        self.assertFalse(self.check({"isUsingDosBox": False}))

    def test_failure_means_no(self):
        with self.assertLogs("lutris.util.log", "ERROR"):
            self.assertFalse(self.check(HTTPError("Unable to connect")))
