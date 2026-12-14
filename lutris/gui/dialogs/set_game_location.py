from gettext import gettext as _

from gi.repository import Gtk

from lutris.gui.dialogs import ModalDialog
from lutris.gui.widgets.common import FileChooserEntry

KEEP_ACTION = "keep"
MOVE_ACTION = "move"


class SetLocationDialog(ModalDialog):
    def __init__(self, parent: Gtk.Window | None = None, default_path: str = "") -> None:
        super().__init__(parent=parent, border_width=24)

        self.set_title(_("Set Game Location"))

        self.action = KEEP_ACTION

        frame = Gtk.Frame(label=_("Location"))
        frame_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.set_child(frame_vbox)

        game_location_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_start=12, margin_end=12)
        game_location_label = Gtk.Label(label=_("Game location:"))
        self._game_location_chooser = FileChooserEntry(
            title=_("Select folder"),
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            text=default_path,
            default_path=default_path,
        )
        self._game_location_chooser.set_valign(Gtk.Align.CENTER)
        self._game_location_chooser.set_size_request(400, -1)
        game_location_box.append(game_location_label)
        game_location_box.append(self._game_location_chooser)
        self._game_location_chooser.set_hexpand(True)

        self.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.add_default_button(_("_OK"), Gtk.ResponseType.OK)

        vbox = Gtk.Box.new(Gtk.Orientation.VERTICAL, 6)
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

        frame_vbox.append(game_location_box)
        frame_vbox.append(vbox)

        self.get_content_area().append(frame)

    @property
    def new_location(self) -> str:
        return self._game_location_chooser.get_path()

    def on_button_toggled(self, _button, action):
        self.action = action
