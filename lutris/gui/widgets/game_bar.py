from datetime import datetime
from gettext import gettext as _
from typing import TYPE_CHECKING

from gi.repository import GObject, Gtk, Pango

from lutris import runners, services
from lutris.database.categories import is_reserved_category
from lutris.database.games import get_game_for_service
from lutris.game import GAME_INSTALLED, GAME_START, GAME_STARTED, GAME_STOPPED, GAME_UPDATED, Game
from lutris.game_actions import get_game_actions
from lutris.gui.widgets.contextual_menu import update_action_widget_visibility
from lutris.util.strings import gtk_safe

if TYPE_CHECKING:
    from lutris.gui.application import LutrisApplication
    from lutris.gui.lutriswindow import LutrisWindow


class GameBar(Gtk.Box):
    __gsignals__ = {
        "category-selected": (GObject.SIGNAL_RUN_FIRST, None, (str,)),
    }

    def __init__(self, db_game: dict, application: "LutrisApplication", window: "LutrisWindow"):
        """Create the game bar with a database row; db_game may be a DbGameDict
        from the games DB or a DBServiceGame from the service games DB."""
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            visible=True,
            margin_top=12,
            margin_left=12,
            margin_bottom=12,
            margin_right=12,
            spacing=6,
        )

        self.application = application
        self.window = window
        self.get_style_context().add_class("game-bar")

        self.game_start_registration = GAME_START.register(self.on_game_state_changed)
        self.game_started_registration = GAME_STARTED.register(self.on_game_state_changed)
        self.game_stopped_registration = GAME_STOPPED.register(self.on_game_state_changed)
        self.game_updated_registration = GAME_UPDATED.register(self.on_game_state_changed)
        self.game_installed_registration = GAME_INSTALLED.register(self.on_game_state_changed)
        self.connect("destroy", self.on_destroy)

        self.set_margin_bottom(12)
        self.db_game = db_game
        self.service = None
        if db_game.get("service"):
            try:
                self.service = services.SERVICES[db_game["service"]]()
            except KeyError:
                pass

        game_id = None
        if "service_id" in db_game:
            self.appid = db_game["service_id"]
            game_id = db_game["id"]
        elif self.service:
            self.appid = db_game["appid"]
            game = get_game_for_service(self.service.id, self.appid)
            if game:
                game_id = game["id"]
        if game_id:
            self.game = application.get_game_by_id(game_id)
        else:
            self.game = Game.create_empty_service_game(db_game, self.service)
        self.update_view()

    def on_destroy(self, widget):
        self.game_start_registration.unregister()
        self.game_started_registration.unregister()
        self.game_stopped_registration.unregister()
        self.game_updated_registration.unregister()
        self.game_installed_registration.unregister()
        return True

    def update_view(self):
        """Populate the view with widgets"""
        game_actions = get_game_actions([self.game], window=self.window, application=self.application)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, visible=True)
        game_label = self.get_game_name_label()
        game_label.set_halign(Gtk.Align.START)
        title_box.pack_start(game_label, False, False, 0)
        subtitle_label = self.get_subtitle_label()
        if subtitle_label is not None:
            title_box.pack_start(subtitle_label, False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, visible=True)
        self.pack_start(row, False, False, 0)
        # Expandable so long titles squeeze (and ellipsize) instead of
        # forcing the whole bar to their natural width.
        row.pack_start(title_box, True, True, 0)

        hbox = Gtk.Box(Gtk.Orientation.HORIZONTAL, spacing=12, visible=True)
        hbox.set_hexpand(True)
        row.pack_start(hbox, True, True, 0)

        self.play_button = self.get_play_button(game_actions)
        hbox.pack_end(self.play_button, False, False, 0)

        hbox.pack_end(self.get_runner_button(), False, False, 0)
        if self.game.playtime:
            hbox.pack_start(self.get_playtime_label(), False, False, 0)
        visible_categories = [c for c in self.game.get_categories() if not is_reserved_category(c)]
        if visible_categories:
            hbox.pack_start(self.get_categories_label(visible_categories), False, False, 0)
        hbox.show_all()

    def get_subtitle_label(self):
        """Return a small dimmed runner • platform line, or None when empty."""
        details = " • ".join(
            part
            for part in (
                runners.get_runner_human_name(self.game.runner.name) if self.game.has_runner else "",
                gtk_safe(self.game.platform or ""),
            )
            if part
        )
        if not details:
            return None
        subtitle_label = Gtk.Label(visible=True)
        subtitle_label.set_halign(Gtk.Align.START)
        subtitle_label.set_ellipsize(Pango.EllipsizeMode.END)
        subtitle_label.set_markup('<span size="smaller">%s</span>' % details)
        subtitle_label.get_style_context().add_class("game-bar-subtitle")
        return subtitle_label

    @staticmethod
    def get_popover_box(primary_button, popover_buttons, primary_opens_popover=False):
        """Creates a box that contains a primary button and a second button that
        opens a popover with the popover_buttons in it; these have a linked
        style so this looks like a single button.

        If primary_opens_popover is true, this method also handled the 'clicked' signal
        of the primary button to trigger the popover as well."""

        def get_popover(parent):
            # Creates the popover widget containing the list of link buttons
            pop = Gtk.Popover()
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
            vbox.set_border_width(9)
            vbox.set_spacing(3)

            for button in popover_buttons:
                vbox.pack_end(button, False, False, 0)

            pop.add(vbox)
            pop.set_position(Gtk.PositionType.TOP)
            pop.set_constrain_to(Gtk.PopoverConstraint.NONE)
            pop.set_relative_to(parent)
            return pop

        box = Gtk.HBox(visible=True)
        style_context = box.get_style_context()
        style_context.add_class("linked")

        box.pack_start(primary_button, False, False, 0)

        if popover_buttons:
            popover_button = Gtk.MenuButton(direction=Gtk.ArrowType.UP, visible=True)
            popover_button.set_size_request(32, 32)
            popover = get_popover(popover_button)
            popover_button.set_popover(popover)
            box.pack_start(popover_button, False, False, 0)

            if primary_opens_popover:
                primary_button.connect("clicked", lambda _x: popover_button.emit("clicked"))

        return box

    def get_link_button(self, text, callback=None):
        """Return a suitable button for a menu popover; this must be
        a ModelButton to be styled correctly."""
        if text == "-":
            return Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, visible=True)

        button = Gtk.ModelButton(text, visible=True, xalign=0.0)
        if callback:
            button.connect("clicked", self.on_link_button_clicked, callback)
        return button

    def get_game_name_label(self):
        """Return the label with the game's title; it squeezes with the bar
        and ellipsizes at the bar's right edge instead of forcing its width."""
        title_label = Gtk.Label(visible=True)
        title_label.set_hexpand(True)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_markup("<span font_desc='16'><b>%s</b></span>" % gtk_safe(self.game.name))
        return title_label

    def get_runner_button(self):
        if not self.game.has_runner:
            return Gtk.Box()
        icon_name = self.game.runner.name + "-symbolic"
        runner_icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
        runner_popover_buttons = self.get_runner_buttons()
        if runner_popover_buttons:
            runner_button = Gtk.Button(image=runner_icon, visible=True)
            return GameBar.get_popover_box(runner_button, runner_popover_buttons, primary_opens_popover=True)

        runner_icon.set_margin_left(0)
        runner_icon.set_margin_right(0)
        return runner_icon

    def get_platform_label(self):
        platform_label = Gtk.Label(visible=True)
        if not self.game.platform:
            return platform_label
        platform_label.set_size_request(120, -1)
        platform_label.set_alignment(0, 0.5)
        platform = gtk_safe(self.game.platform)
        platform_label.set_tooltip_markup(platform)
        platform_label.set_markup(_("Platform:\n<b>%s</b>") % platform)
        platform_label.set_property("ellipsize", Pango.EllipsizeMode.END)
        return platform_label

    def get_playtime_label(self):
        """Return the label containing the playtime info"""
        playtime_label = Gtk.Label(visible=True)
        playtime_label.set_size_request(120, -1)
        playtime_label.set_alignment(0, 0.5)
        playtime_label.set_markup(_("Time played:\n<b>%s</b>") % self.game.formatted_playtime)
        return playtime_label

    def get_categories_label(self, categories):
        """Return a label showing categories as clickable links that navigate the sidebar"""
        label = Gtk.Label(visible=True, ellipsize=Pango.EllipsizeMode.END)
        label.set_size_request(120, -1)
        label.set_alignment(0, 0.5)
        sorted_cats = sorted(categories)
        links = ", ".join('<a href="%s">%s</a>' % (gtk_safe(c), gtk_safe(c)) for c in sorted_cats)
        label.set_markup(_("Categories:\n<b>%s</b>") % links)
        label.connect("activate-link", self.on_category_link_clicked)
        # Gtk.Label internally resets has-tooltip during layout via the undocumented
        # gtk_label_ensure_has_tooltip(), which sets it based solely on whether any
        # <a> tag has a title attribute. This silently overrides set_tooltip_text().
        # The EventBox is unaffected and reliably shows the full category list,
        # including any names hidden by ellipsization.
        wrapper = Gtk.EventBox(visible=True)
        wrapper.set_tooltip_text(", ".join(sorted_cats))
        wrapper.add(label)
        return wrapper

    def on_category_link_clicked(self, _label, uri):
        self.emit("category-selected", uri)
        return True

    def get_last_played_label(self):
        """Return the label containing the last played info"""
        last_played_label = Gtk.Label(visible=True)
        last_played_label.set_size_request(120, -1)
        last_played_label.set_alignment(0, 0.5)
        lastplayed = datetime.fromtimestamp(self.game.lastplayed)
        last_played_label.set_markup(_("Last played:\n<b>%s</b>") % lastplayed.strftime("%b %-d %Y"))
        return last_played_label

    def get_locate_installed_game_button(self, game_actions):
        """Return a button to locate an existing install"""
        button = self.get_link_button(_("Locate installed game"))
        button.connect("clicked", game_actions.on_locate_installed_game)
        return button

    def get_play_button(self, game_actions):
        """Return the widget for install/play/stop and game config"""
        button = Gtk.Button(visible=True)
        button.set_size_request(148, 40)
        game_buttons = None

        if self.game.is_installed:
            game_buttons = self.get_game_buttons(game_actions)
            if self.game.state == self.game.STATE_STOPPED:
                button.set_label(_("Play"))
                button.connect("clicked", game_actions.on_game_launch)
                button.set_sensitive(game_actions.is_game_launchable)
                button.get_style_context().add_class("suggested-action")
            elif self.game.state == self.game.STATE_LAUNCHING:
                button.set_label(_("Launching"))
                button.set_sensitive(False)
            else:
                button.set_label(_("Stop"))
                button.connect("clicked", game_actions.on_game_stop)
                button.set_sensitive(game_actions.is_game_running)
        else:
            button.set_label(_("Install"))
            button.connect("clicked", game_actions.on_install_clicked)
            button.set_sensitive(game_actions.is_installable)
            button.get_style_context().add_class("suggested-action")
            if self.service:
                if self.service.local:
                    # Local services don't show an install dialog, they can be launched directly
                    button.set_label(_("Play"))
                if self.service.drm_free:
                    game_buttons = [self.get_locate_installed_game_button(game_actions)]

        if game_buttons:
            button.set_size_request(100, 40)
            box = GameBar.get_popover_box(button, game_buttons)
            return box
        return button

    def get_game_buttons(self, game_actions):
        """Return a list of buttons to use in the panel"""
        displayed = game_actions.get_displayed_entries()
        buttons = []
        button_visibility = {}
        for action_id, label, callback in game_actions.get_game_actions():
            if action_id in ("play", "stop", "install"):
                continue
            button = self.get_link_button(label, callback)
            if action_id:
                button_visibility[button] = displayed.get(action_id, True)
            buttons.append(button)

        update_action_widget_visibility(buttons, lambda w: button_visibility.get(w, None))
        return buttons

    def get_runner_buttons(self):
        buttons = []
        if self.game.has_runner and self.game.is_installed:
            runner = runners.import_runner(self.game.runner_name)(self.game.config)
            for _name, label, callback in runner.context_menu_entries:
                button = self.get_link_button(label, callback)
                buttons.append(button)
        return buttons

    def on_link_button_clicked(self, button, callback):
        """Callback for link buttons. Closes the popover then runs the actual action"""
        popover = button.get_parent().get_parent()
        popover.popdown()
        callback(button)

    def on_install_clicked(self, button):
        """Handler for installing service games"""
        self.service.install(self.db_game)

    def on_game_state_changed(self, game: Game) -> None:
        """Handler called when the game has changed state"""
        if (self.game.is_db_stored and game.id == self.game.id) or (self.appid and game.appid == self.appid):
            self.game = game
        elif self.game != game:
            return

        for child in self.get_children():
            child.destroy()
        self.update_view()
