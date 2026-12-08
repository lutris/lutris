from unittest import TestCase
from unittest.mock import patch

from lutris.services.base import AuthTokenExpiredError
from lutris.services.lutris import LutrisService
from lutris.services.steam import SteamService
from lutris.services.ubisoft import UbisoftConnectService
from lutris.util.http import HTTPError


class TestLoadRaisesOnFailure(TestCase):
    """load() must raise when it can't fetch the library, so start_reload() restores the previous
    games, rather than returning quietly and leaving the library empty"""

    def test_steam_without_steamid(self):
        with patch("lutris.services.steam.get_active_steamid64", return_value=None):
            with self.assertRaises(RuntimeError):
                SteamService().load()

    def test_lutris_library_request_fails(self):
        with (
            patch("lutris.services.lutris.read_api_key", return_value={"token": "abc"}),
            patch("lutris.util.http.Request.get", side_effect=HTTPError("Unavailable", code=503)),
        ):
            with self.assertRaises(HTTPError):
                LutrisService().load()

    def test_ubisoft_authorisation_fails(self):
        service = UbisoftConnectService()
        with (
            patch.object(service, "load_credentials", return_value={}),
            patch.object(service.client, "authorise_with_stored_credentials", side_effect=RuntimeError("Session lost")),
        ):
            with self.assertRaises(AuthTokenExpiredError):
                service.load()
