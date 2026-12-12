from gettext import gettext as _

from gi.repository import GObject, Gtk

from lutris import settings
from lutris.gui.config.base_config_box import BaseConfigBox
from lutris.gui.widgets.scaled_image import ScaledImage
from lutris.services import SERVICES


class ServicesBox(BaseConfigBox):
    __gsignals__ = {
        "services-changed": (GObject.SIGNAL_RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__()
        self.add(self.get_section_label(_("Enable integrations with game sources")))
        self.add(
            self.get_description_label(
                _("Access your game libraries from various sources. Changes require a restart to take effect.")
            )
        )
        self.frame = Gtk.Frame(visible=True, shadow_type=Gtk.ShadowType.ETCHED_IN)
        self.listbox = Gtk.ListBox(visible=True)
        self.frame.add(self.listbox)
        self.pack_start(self.frame, False, False, 0)

    def populate_services(self):
        for service_key in SERVICES:
            list_box_row = Gtk.ListBoxRow(visible=True)
            list_box_row.set_selectable(False)
            list_box_row.set_activatable(False)
            list_box_row.add(self._get_service_box(service_key))
            self.listbox.add(list_box_row)

    def _get_service_box(self, service_key):
        box = Gtk.Box(
            spacing=12,
            margin_right=12,
            margin_left=12,
            margin_top=12,
            margin_bottom=12,
            height_request=32,
            visible=True,
        )
        in_games_view_key = service_key + "_in_games_view"
        service = SERVICES[service_key]
        is_active = settings.read_bool_setting(service_key, section="services")
        is_in_games_view = settings.read_bool_setting(in_games_view_key, default=True, section="services")

        icon = ScaledImage.get_runtime_icon_image(
            service.icon, service.id, scale_factor=self.get_scale_factor(), visible=True
        )
        box.pack_start(icon, False, False, 0)
        service_label_box = Gtk.VBox(visible=True)
        label = Gtk.Label(visible=True)
        label.set_markup(f"<b>{service.name}</b>")
        label.set_alignment(0, 0.5)
        service_label_box.pack_start(label, False, False, 0)

        if service.description:
            desc_label = Gtk.Label(visible=True, wrap=True)
            desc_label.set_alignment(0, 0.5)
            desc_label.set_text(service.description)
            service_label_box.pack_start(desc_label, False, False, 0)

        include_in_games_checkbox = Gtk.CheckButton(
            _("Show games from this source in the games view"),
            visible=is_active,
            active=is_in_games_view,
            halign=Gtk.Align.START,
        )
        style_context = include_in_games_checkbox.get_style_context()
        style_context.add_class("smallcheckbox")  # teeny tiny!
        style_context.add_class("cuddledcheckbox")  # remove spacing around the checkbox
        include_in_games_checkbox.connect("toggled", self._on_include_in_games_change, in_games_view_key)
        service_label_box.pack_start(include_in_games_checkbox, False, False, 0)

        launcher_box = self._get_launcher_box(service_key, service)
        if launcher_box:
            service_label_box.pack_start(launcher_box, False, False, 4)

        box.pack_start(service_label_box, True, True, 0)

        checkbox = Gtk.Switch(visible=True)
        checkbox.set_active(is_active)
        checkbox.connect("state-set", self._on_service_change, service_key, include_in_games_checkbox)
        alignment = Gtk.Alignment.new(0.5, 0.5, 0, 0)
        alignment.show()
        alignment.add(checkbox)
        box.pack_start(alignment, False, False, 6)

        return box

    def _get_launcher_box(self, service_key, service):
        """Build a launcher selector for services that offer more than one."""
        options = [(key, label) for key, label, available in service.get_launcher_options() if available]
        if len(options) < 2:
            return None
        box = Gtk.Box(spacing=6, visible=True, halign=Gtk.Align.START)
        label = Gtk.Label(label=_("Launcher:"), visible=True)
        box.pack_start(label, False, False, 0)
        combo = Gtk.ComboBoxText(visible=True)
        for key, option_label in options:
            combo.append(key, option_label)
        combo.set_active_id(service.get_launcher_mode())
        combo.connect("changed", self._on_launcher_change, service_key)
        box.pack_start(combo, False, False, 0)
        return box

    def _on_launcher_change(self, widget, service_key):
        launcher_key = widget.get_active_id()
        service = SERVICES[service_key]
        if launcher_key and service.launcher_setting:
            settings.write_setting(service.launcher_setting, launcher_key, section="services")
            self.emit("services-changed")

    def _on_service_change(self, widget, state, setting_key, include_in_games_checkbox):
        """Save a setting when an option is toggled"""
        settings.write_setting(setting_key, state, section="services")
        include_in_games_checkbox.set_visible(state)
        # if you can't view the games in their own service view, then
        # you need to see the min the name view, so make them visible there.
        include_in_games_checkbox.set_active(True)
        self.emit("services-changed")

    def _on_include_in_games_change(self, widget, setting_key):
        """Save a setting when an option is toggled"""
        state = widget.get_active()
        settings.write_setting(setting_key, state, section="services")
