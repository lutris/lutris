import os
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from lutris import settings
from lutris.gui.widgets.sidebar import LutrisSidebar
from lutris.services.base import BaseService, OnlineService
from lutris.util.test_config import setup_test_environment

setup_test_environment()


# The sidebar sorts rows by service id, so these use real ones
class FakeStore(OnlineService):
    id = "egs"
    name = "Fake Store"
    icon = "gog"
    login = Mock()
    is_authenticated = Mock()


class OtherStore(FakeStore):
    id = "gog"
    name = "Other Store"


class BrokenStore(FakeStore):
    id = "ea_app"

    def __init__(self):
        raise ValueError("Unreadable credentials")


class OfflineSource(BaseService):
    id = "xdg"
    name = "Offline Source"
    icon = "linux"


XDISPLAY_NOT_SET = not os.environ.get("DISPLAY", None)


@skipIf(XDISPLAY_NOT_SET, "Skipping sidebar test, widgets require a DISPLAY in order to be created.")
class SidebarServicesTest(TestCase):
    def setUp(self):
        FakeStore.login.reset_mock()
        FakeStore.is_authenticated.reset_mock(side_effect=True)
        FakeStore.is_authenticated.return_value = False
        for patcher in (
            patch.object(settings, "read_setting", return_value="service"),  # collapsed sections
            patch.object(settings, "write_setting"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sidebar = LutrisSidebar(Mock())
        self.enable(BrokenStore, OtherStore, OfflineSource, FakeStore)

    def enable(self, *service_classes):
        enabled = {service_class.id: service_class for service_class in service_classes}
        with patch("lutris.services.get_enabled_services", return_value=enabled):
            self.sidebar.update_rows()

    def get_online_service_ids(self):
        return [service.id for service in self.sidebar.get_online_services()]

    def test_lists_loaded_online_services_in_order(self):
        self.assertEqual(self.get_online_service_ids(), ["gog", "egs"])

    def test_does_not_list_disabled_services(self):
        self.enable(OfflineSource, FakeStore)
        self.assertEqual(self.get_online_service_ids(), ["egs"])

    def test_connecting_reveals_selects_and_logs_in(self):
        self.assertTrue(self.sidebar.is_section_collapsed("service"))
        self.sidebar.connect_service("egs")
        self.assertFalse(self.sidebar.is_section_collapsed("service"))
        self.assertEqual(self.sidebar.selected_category, ("service", "egs"))
        FakeStore.login.assert_called_once()

    def test_connecting_an_authenticated_service_does_not_log_in(self):
        FakeStore.is_authenticated.return_value = True
        self.sidebar.connect_service("egs")
        self.assertEqual(self.sidebar.selected_category, ("service", "egs"))
        FakeStore.login.assert_not_called()

    def test_connecting_logs_in_if_authentication_is_unknown(self):
        FakeStore.is_authenticated.side_effect = ValueError("Unreadable credentials")
        self.sidebar.connect_service("egs")
        FakeStore.login.assert_called_once()
