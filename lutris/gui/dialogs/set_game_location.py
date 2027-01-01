import os
from gettext import gettext as _

from gi.repository import Gtk

from lutris.gui.dialogs import ModalDialog
from lutris.gui.widgets.common import FileChooserEntry

KEEP_ACTION = "keep"
MOVE_ACTION = "move"


class SetLocationDialog(ModalDialog):
    def __init__(self, parent: Gtk.Window | None = None, default_path: str = "") -> None:
        super().__init__(parent=parent, border_width=24, use_header_bar=True)

        self.set_title(_("Set Game Location"))

        self.action = KEEP_ACTION

        game_location_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        game_location_label = Gtk.Label(label=_("Game location:"))
        self._game_location_chooser = FileChooserEntry(
            title=_("Select folder"),
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            text=default_path,
            default_path=default_path,
        )
        self._game_location_chooser.set_valign(Gtk.Align.CENTER)
        self._game_location_chooser.connect("changed", self.on_location_changed)
        self._game_location_chooser.set_size_request(400, -1)
        game_location_box.append(game_location_label)
        game_location_box.append(self._game_location_chooser)
        self._game_location_chooser.set_hexpand(True)

        self.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self._ok_button = self.add_default_button(_("Set Location"), Gtk.ResponseType.OK)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        keep_button = Gtk.CheckButton(label=_("Game is already at location"), halign=Gtk.Align.START)
        keep_button.connect("toggled", self.on_button_toggled, KEEP_ACTION)
        vbox.append(keep_button)
        move_button = Gtk.CheckButton(label=_("Move game inside directory"), halign=Gtk.Align.START)
        move_button.set_group(keep_button)
        move_button.connect("toggled", self.on_button_toggled, MOVE_ACTION)
        vbox.append(move_button)
        move_caption = Gtk.Label(
            label=_('Ex. "/path/to/game" -> "/new/folder" becomes "/new/folder/game"'),
            halign=Gtk.Align.START,
            margin_start=28,
            wrap=True,
        )
        move_caption.add_css_class("dim-label")
        vbox.append(move_caption)

        # Set the default radio button option to be the option that does not move the game
        keep_button.set_active(True)

        content_area = self.get_content_area()
        content_area.set_spacing(12)
        content_area.append(game_location_box)
        content_area.append(vbox)

    @property
    def new_location(self) -> str:
        return self._game_location_chooser.get_path()

    def on_button_toggled(self, button: Gtk.CheckButton, action: str) -> None:
        if button.get_active():
            self.action = action
            self._ok_button.set_label(_("Move") if action == MOVE_ACTION else _("Set Location"))
            self._update_ok_button()

    def on_location_changed(self, _chooser: FileChooserEntry) -> None:
        self._update_ok_button()

    def _update_ok_button(self) -> None:
        # A game can only already be in a folder that exists; moving creates it.
        location = self.new_location
        self._ok_button.set_sensitive(bool(location) and (self.action == MOVE_ACTION or os.path.isdir(location)))
