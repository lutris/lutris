from typing import TYPE_CHECKING, Callable

from gi.repository import Gdk, GObject, Gtk

from lutris.database.games import get_game_for_service
from lutris.database.services import ServiceGameCollection
from lutris.game import GAME_START, GAME_STARTED, GAME_STOPPED, Game
from lutris.game_actions import GameActions, get_game_actions
from lutris.gui.views.game_item import GameItem
from lutris.gui.widgets import EMPTY_NOTIFICATION_REGISTRATION
from lutris.gui.widgets.contextual_menu import ContextualMenu
from lutris.gui.widgets.game_cover import GameCoverWidget
from lutris.gui.widgets.utils import get_application
from lutris.util.log import logger

# What a view's create_cell() returns: the cell widget, the cover in it, and the label
# for the game's name, if it has one.
CoverCell = tuple[Gtk.Widget, GameCoverWidget, Gtk.Label | None]
CreateCellFunction = Callable[[], CoverCell]


class GameView:
    # pylint: disable=no-member

    if TYPE_CHECKING:
        # GameView is a mixin always used with Gtk.Widget subclasses;
        # declare get_root so mypy can resolve it.
        def get_root(self) -> Gtk.Root | None: ...

    __gsignals__ = {
        "game-selected": (GObject.SIGNAL_RUN_FIRST, None, (object,)),
        "game-activated": (GObject.SIGNAL_RUN_FIRST, None, (str,)),
    }

    # Whether covers show platform badges, when badges are shown at all; the list view
    # has a platform column instead.
    shows_platform_badges = True

    # The covers in bound cells, so the badges and launch-bounce animation can be
    # applied to them in place.
    _bound_covers: set[GameCoverWidget]
    _launching_game_ids: set[str]

    def __init__(self):
        self.game_store = None
        self.service = None
        self.service_media = None
        self.game_start_registration = EMPTY_NOTIFICATION_REGISTRATION
        self.game_started_registration = EMPTY_NOTIFICATION_REGISTRATION
        self.game_stopped_registration = EMPTY_NOTIFICATION_REGISTRATION
        self._bound_covers = set()
        self._launching_game_ids = set()
        self._show_badges = False

    @property
    def show_badges(self) -> bool:
        return self._show_badges

    @show_badges.setter
    def show_badges(self, value: bool) -> None:
        self._show_badges = bool(value)
        for cover in self._bound_covers:
            self._update_cover(cover)

    def make_cover_factory(self, create_cell: CreateCellFunction) -> Gtk.SignalListItemFactory:
        """Make a factory for cells showing a game's cover; create_cell() builds a cell's
        widgets, and returns the cell, its GameCoverWidget and its name label, or None
        if it has no label."""
        factory = Gtk.SignalListItemFactory()

        def on_setup(_factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            cell, cover, label = create_cell()
            list_item.set_child(cell)
            list_item._cover = cover  # type: ignore[attr-defined]
            list_item._label = label  # type: ignore[attr-defined]

        def on_bind(_factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            item = list_item.get_item()
            assert isinstance(item, GameItem)
            # Stash the bound item on the cell as well as the cover, so right-click
            # can map pick() to a row from any descendant of the cell.
            list_item.get_child()._bound_item = item  # type: ignore[union-attr]
            self._bind_cover(list_item._cover, list_item._label, item)  # type: ignore[attr-defined]

        def on_unbind(_factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
            self._unbind_cover(list_item._cover)  # type: ignore[attr-defined]
            list_item.get_child()._bound_item = None  # type: ignore[union-attr]

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)
        return factory

    def _bind_cover(self, cover: GameCoverWidget, label: Gtk.Label | None, item: GameItem) -> None:
        """Show the item in the cover of a cell being bound, and its name in the label
        if there is one, and keep showing them as it changes, since a GameItem that
        changes is not bound to its cell again."""
        self._bound_covers.add(cover)

        # Size tracks the current service_media rather than being baked into the
        # factory, so zoom changes take effect on the next bind.
        width, height = self.game_store.service_media.size
        cover.set_expected_size(width, height)

        def update() -> None:
            self._update_cover(cover)
            if label:
                label.set_label(item.name)

        handler_id = item.connect("notify", lambda *_args: update())
        cover._bound_item = item  # type: ignore[attr-defined]
        cover._handler_id = handler_id  # type: ignore[attr-defined]
        update()

    def _unbind_cover(self, cover: GameCoverWidget) -> None:
        item = cover._bound_item  # type: ignore[attr-defined]
        handler_id = cover._handler_id  # type: ignore[attr-defined]
        cover._bound_item = None  # type: ignore[attr-defined]
        cover._handler_id = None  # type: ignore[attr-defined]

        self._bound_covers.discard(cover)
        if item and handler_id:
            item.disconnect(handler_id)
        self._apply_launching_to_cover(cover, False)

    def _update_cover(self, cover: GameCoverWidget) -> None:
        item = getattr(cover, "_bound_item", None)
        if item is None:
            return
        cover.set_data(
            game_id=item.id,
            service=self.service,
            media_paths=item.media_paths or [],
            platform=item.platform,
            is_installed=item.installed,
            show_platform_badges=self._show_badges and self.shows_platform_badges,
            show_missing_badge=self._show_badges,
        )
        # Re-apply the launching CSS class if this game is mid-bounce and scrolled
        # back into view.
        self._apply_launching_to_cover(cover, self.is_launching(item.id))

    # on_game_start() calls set_launching(), which toggles the "launching" CSS class on
    # the game's bound covers; CSS keyframes do the bounce itself.

    @staticmethod
    def _apply_launching_to_cover(cover: GameCoverWidget, launching: bool) -> None:
        if launching:
            cover.add_css_class("launching")
        else:
            cover.remove_css_class("launching")

    def _apply_launching_for_game(self, game_id: str, launching: bool) -> None:
        for cover in self._bound_covers:
            item = getattr(cover, "_bound_item", None)
            if item is not None and item.id == game_id:
                self._apply_launching_to_cover(cover, launching)

    def is_launching(self, game_id: str) -> bool:
        return game_id in self._launching_game_ids

    def set_launching(self, game_id: str, launching: bool) -> None:
        if launching:
            if game_id not in self._launching_game_ids:
                self._launching_game_ids.add(game_id)
                self._apply_launching_for_game(game_id, True)
        elif game_id in self._launching_game_ids:
            self._launching_game_ids.discard(game_id)
            self._apply_launching_for_game(game_id, False)

    def connect_signals(self):
        """Signal handlers common to all views.

        Cell-level concerns (MEDIA_CACHE_INVALIDATED, MISSING_GAMES.updated)
        are registered per-cover in GameCoverWidget — a view-level
        queue_draw doesn't reach factory children's snapshots in GTK 4."""
        click_gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click_gesture.connect("pressed", self.popup_contextual_menu)
        self.add_controller(click_gesture)

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self.handle_key_press)
        self.add_controller(key_controller)

        self.game_start_registration = GAME_START.register(self.on_game_start)
        self.game_started_registration = GAME_STARTED.register(self.on_game_finished_launching)
        self.game_stopped_registration = GAME_STOPPED.register(self.on_game_finished_launching)

    def set_game_store(self, game_store):
        self.game_store = game_store
        self.service = game_store.service
        self.service_media = game_store.service_media

    def disconnect_notifications(self) -> None:
        """Unregister the NotificationSource subscriptions this view holds.

        Must be called before unparenting the view — otherwise the registrations
        keep the view alive and its callbacks continue firing on a detached widget.
        """
        self.game_start_registration.unregister()
        self.game_started_registration.unregister()
        self.game_stopped_registration.unregister()

    def popup_contextual_menu(self, gesture, _n_press, x, y):
        """Contextual menu."""
        current_path = self.get_path_at(x, y)
        if current_path is not None:
            selection = self.get_selected()
            if current_path not in selection:
                selection = [current_path]
                self.set_selected(selection)

            game_actions = self.get_game_actions_for_paths(selection)
            contextual_menu = ContextualMenu(game_actions.get_game_actions())
            contextual_menu.popup_at(self, x, y, game_actions)
            return True

    def get_selected_game_actions(self) -> GameActions:
        return self.get_game_actions_for_paths(self.get_selected())

    def get_game_actions_for_paths(self, paths) -> GameActions:
        from lutris.gui.lutriswindow import LutrisWindow  # avoid circular import at module level

        game_ids = [self.get_game_id_for_path(path) for path in paths]
        games = self._get_games_by_ids(game_ids)

        window = self.get_root()
        if not isinstance(window, LutrisWindow):
            raise TypeError("GameView must be contained in a LutrisWindow, not %s" % type(window).__name__)
        return get_game_actions(games, window=window)

    def _get_games_by_ids(self, game_ids: list[str]) -> list[Game]:
        """Resolves a list of game-ids to a list of game objects,
        looking up running games, service games and all that."""

        def _get_game_by_id(id_to_find: str) -> Game:
            application = get_application()
            return application.get_game_by_id(id_to_find) if application else Game(id_to_find)

        games = []
        for game_id in game_ids:
            if self.service:
                db_game = get_game_for_service(self.service.id, game_id)

                if db_game:
                    if db_game["id"]:
                        games.append(_get_game_by_id(db_game["id"]))
                else:
                    service_game = ServiceGameCollection.get_game(self.service.id, game_id)
                    if service_game:
                        games.append(Game.create_empty_service_game(service_game, self.service))
            elif game_id:
                games.append(_get_game_by_id(game_id))

        return games

    def get_selected_game_id(self):
        """Returns the ID of the selected game, if there is exactly one- or
        None if there is no selection or a multiple-selection."""
        selected = self.get_selected()
        if len(selected) == 1:
            return self.get_game_id_for_path(selected[0])
        return None

    def handle_key_press(self, _controller, keyval, _keycode, _state):  # pylint: disable=unused-argument
        try:
            key = keyval
            if key == Gdk.KEY_Delete:
                game_actions = self.get_selected_game_actions()
                if game_actions.is_game_removable:
                    game_actions.on_remove_game(self)
            elif key == Gdk.KEY_Break:
                game_actions = self.get_selected_game_actions()
                if game_actions.is_game_running:
                    game_actions.on_game_stop(self)
        except Exception as ex:
            logger.exception("Unable to handle key press: %s", ex)

    def get_toplevel(self):
        raise NotImplementedError()

    def get_selected(self):
        return []

    def set_selected(self, paths, scroll_into_view=False):
        raise NotImplementedError()

    def get_game_id_for_path(self, path):
        raise NotImplementedError()

    def get_path_for_game_id(self, game_id):
        raise NotImplementedError()

    def on_game_start(self, game: Game) -> None:
        """Turn on the launch-bounce animation for this game.

        Cleared by GAME_STARTED (transition to STATE_RUNNING) or GAME_STOPPED.
        The view drives the actual animation in CSS via the `.launching` class
        toggled by set_launching()."""
        self.set_launching(game.id, True)

    def on_game_finished_launching(self, game: Game) -> None:
        self.set_launching(game.id, False)
