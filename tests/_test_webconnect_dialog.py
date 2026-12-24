"""Check that the initial GTK4 WebKit navigation has all handlers and settings."""

from unittest import TestCase
from unittest.mock import Mock, patch

from lutris.gui.dialogs import webconnect_dialog


class TestWebConnectDialog(TestCase):
    def test_attaches_navigation_callbacks_before_the_first_load(self):
        service = Mock(is_login_in_progress=False, login_url="about:blank", login_user_agent="test-agent")
        dialog = Mock()
        webview = Mock()
        load_urls = []

        def observe_load(uri):
            load_urls.append(uri)
            self.assertEqual(
                [call.args[0] for call in webview.connect.call_args_list],
                ["load-changed", "create", "decide-policy"],
            )
            webview.get_settings.return_value.set_user_agent.assert_called_once_with("test-agent")
            dialog.get_content_area.return_value.append.assert_called_once_with(webview)
            dialog.connect.assert_called_once_with("destroy", dialog.on_destroy)

        webview.load_uri.side_effect = observe_load
        with (
            patch.object(webconnect_dialog, "WebKit") as webkit,
            patch.object(webconnect_dialog, "get_system_proxy", return_value=None),
            patch.object(webconnect_dialog, "LutrisConfig") as config,
            patch.object(webconnect_dialog, "super", create=True),
            patch.dict("os.environ", {"http_proxy": ""}),
        ):
            webkit.WebView.return_value = webview
            config.return_value.system_config = {}
            webconnect_dialog.WebConnectDialog.__init__(dialog, service)
        self.assertEqual(load_urls, ["about:blank"])
