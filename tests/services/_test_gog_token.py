"""Tests for GOGService.request_token() error handling."""

import unittest
from unittest.mock import patch

from lutris.services.gog import GOGService
from lutris.util.http import HTTPError


class TestGOGRequestTokenErrors(unittest.TestCase):
    def setUp(self):
        self.service = GOGService()

    def _request_token_failing_with(self, error):
        with (
            patch("lutris.services.gog.Request.get", side_effect=error),
            patch.object(self.service, "logout") as logout,
        ):
            try:
                self.service.request_token(refresh_token="refresh")
            finally:
                self.logout_called = logout.called

    def test_connection_failure_keeps_credentials(self):
        error = HTTPError("Unable to connect to server https://auth.gog.com/token: offline")
        with self.assertRaises(HTTPError):
            self._request_token_failing_with(error)
        self.assertFalse(self.logout_called)

    def test_server_error_keeps_credentials(self):
        with self.assertRaises(HTTPError):
            self._request_token_failing_with(HTTPError("HTTP Error 503", code=503))
        self.assertFalse(self.logout_called)

    def test_rejected_token_logs_out(self):
        with self.assertLogs("lutris.util.log", level="ERROR"):
            self._request_token_failing_with(HTTPError("HTTP Error 400: Bad Request", code=400))
        self.assertTrue(self.logout_called)
