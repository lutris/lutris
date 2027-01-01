"""WebConnect uses the GTK4 WebKitGTK 6 API; no web session is needed for these tests."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import gi

gi.require_version("WebKit", "6.0")
from gi.repository import WebKit

from lutris.gui.dialogs import webconnect_dialog
from lutris.gui.dialogs.webconnect_dialog import WebConnectDialog, WebPopupDialog


class TestWebConnectApi(TestCase):
    def make_view(self):
        return MagicMock(spec=WebKit.WebView)

    def test_navigation_runs_service_script_using_current_api(self):
        uri = "https://example.invalid/ready"
        script = "window.location.replace('/next');"
        view = self.make_view()
        view.get_uri.return_value = uri
        dialog = SimpleNamespace(service=SimpleNamespace(scripts={uri: script}))

        self.assertTrue(WebConnectDialog.on_navigation(dialog, view, WebKit.LoadEvent.FINISHED))
        view.evaluate_javascript.assert_called_once_with(script, -1, None, None, None, None, None)

    def test_popup_uses_related_view_constructor_property(self):
        source = self.make_view()
        uri = "https://example.invalid/popup"
        navigation = MagicMock()
        navigation.get_request.return_value.get_uri.return_value = uri
        dialog = SimpleNamespace()
        with (
            patch("lutris.gui.dialogs.webconnect_dialog.WebKit.WebView", spec=WebKit.WebView) as constructor,
            patch("lutris.gui.dialogs.webconnect_dialog.WebPopupDialog") as popup,
        ):
            view = WebConnectDialog.on_webview_popup(dialog, source, navigation)

        constructor.assert_called_once_with(related_view=source)
        self.assertIs(view, constructor.return_value)
        popup.assert_called_once_with(view, uri, parent=dialog)

    def test_nested_popup_uses_related_view_and_leaves_loading_to_dialog(self):
        source = self.make_view()
        uri = "https://example.invalid/nested"
        navigation = MagicMock()
        navigation.get_request.return_value.get_uri.return_value = uri
        dialog = SimpleNamespace()
        create_popup = WebPopupDialog.on_new_webview_popup
        with (
            patch("lutris.gui.dialogs.webconnect_dialog.WebKit.WebView", spec=WebKit.WebView) as constructor,
            patch("lutris.gui.dialogs.webconnect_dialog.WebPopupDialog") as popup,
        ):
            view = create_popup(dialog, source, navigation)

        constructor.assert_called_once_with(related_view=source)
        self.assertIs(view, constructor.return_value)
        popup.assert_called_once_with(view, uri, parent=dialog)
        view.load_uri.assert_not_called()

    def test_proxy_settings_pass_default_ignore_hosts(self):
        service = MagicMock(is_login_in_progress=False, login_url="about:blank")
        dialog = MagicMock()
        proxy_uri = "http://proxy.example.invalid:8080"
        with (
            patch.object(webconnect_dialog, "WebKit") as webkit,
            patch.object(webconnect_dialog, "LutrisConfig") as config,
            patch.object(webconnect_dialog, "super", create=True),
            patch.dict("os.environ", {"http_proxy": proxy_uri}),
        ):
            config.return_value.system_config = {}
            WebConnectDialog.__init__(dialog, service)

        webkit.NetworkProxySettings.new.assert_called_once_with(proxy_uri, None)
        dialog.network_session.set_proxy_settings.assert_called_once_with(
            webkit.NetworkProxyMode.CUSTOM, webkit.NetworkProxySettings.new.return_value
        )
