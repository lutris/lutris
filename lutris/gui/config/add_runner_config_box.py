"""Add, remove and configure runners"""

from gettext import gettext as _

from gi.repository import GObject, Gtk

from lutris.gui.config.create_runner_config_dialog import EditRunnerConfigDialog


class AddRunnerConfigBox(Gtk.Box):
    """Create New Runner Section"""

    __gsignals__ = {"show-created": (GObject.SIGNAL_RUN_FIRST, None, (Gtk.Window,))}

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin_start=12, margin_end=12, spacing=6, **kwargs)

        self.label = Gtk.Label(visible=True)
        self.label.set_markup(f"<b>{_('Add runner config')}</b>")
        self.label.set_yalign(0.5)
        self.append(self.label)
        self.label.set_vexpand(True)

        self.description_label = Gtk.Label(visible=True)
        self.description_label.set_markup(_("Create a new runner config for Lutris"))
        self.description_label.set_wrap(True)
        self.description_label.set_yalign(0.5)
        self.append(self.description_label)
        self.description_label.set_vexpand(True)

        self.add_runner_config_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.add_runner_config_button.connect("clicked", self.on_add_runner_config)
        self.add_runner_config_button.set_tooltip_text(_("Create Runner config"))
        self.add_runner_config_button.get_style_context().add_class("circular")
        self.append(self.add_runner_config_button)

    def on_add_runner_config(self, widget):
        try:
            window = self.get_root()
            application = window.get_application()
            create_runner_dialog = application.show_window(EditRunnerConfigDialog, parent=window)
            self.emit("show-created", create_runner_dialog)
        except RuntimeError as e:
            raise RuntimeError("Cannot open create runner window") from e
