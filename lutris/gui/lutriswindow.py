"""Main window for the Lutris interface."""

# pylint: disable=too-many-lines
# pylint: disable=no-member
import os
from collections import namedtuple
from collections.abc import Callable, Iterable
from datetime import datetime
from gettext import gettext as _
from gettext import ngettext
from typing import cast

from gi.repository import Gdk, Gio, GLib, Gtk

from lutris import services, settings
from lutris.api import (
    LUTRIS_ACCOUNT_CONNECTED,
    LUTRIS_ACCOUNT_DISCONNECTED,
    get_runtime_versions,
    read_api_key,
)
from lutris.database import categories as categories_db
from lutris.database import games as games_db
from lutris.database import saved_searches as saved_searches_db
from lutris.database.categories import CATEGORIES_UPDATED
from lutris.database.saved_searches import SAVED_SEARCHES_UPDATED
from lutris.database.services import ServiceGameCollection
from lutris.exceptions import EsyncLimitError, InvalidSearchTermError
from lutris.game import (
    GAME_INSTALLED,
    GAME_LAUNCH_STATUS,
    GAME_STOPPED,
    GAME_UNHANDLED_ERROR,
    GAME_UPDATED,
    Game,
)
from lutris.gui import dialogs
from lutris.gui.addgameswindow import AddGamesWindow
from lutris.gui.config.edit_saved_search import SearchFiltersBox
from lutris.gui.config.preferences_dialog import PreferencesDialog
from lutris.gui.dialogs import ClientLoginDialog, ErrorDialog, QuestionDialog, get_error_handler, register_error_handler
from lutris.gui.dialogs.delegates import DialogInstallUIDelegate, DialogLaunchUIDelegate
from lutris.gui.dialogs.game_import import ImportGameDialog
from lutris.gui.download_queue import DownloadQueue
from lutris.gui.views.grid import GameGridView
from lutris.gui.views.list import GameListView
from lutris.gui.views.store import GameStore
from lutris.gui.widgets.game_bar import GameBar
from lutris.gui.widgets.progress_box import ProgressBox, ProgressInfo
from lutris.gui.widgets.sidebar import LutrisSidebar, SidebarRow
from lutris.gui.widgets.stock_icon_image import StockIconImage
from lutris.gui.widgets.utils import get_widget_children, keep_square, load_icon_theme, open_uri, set_cursor_by_name
from lutris.runtime import ComponentUpdater, RunnerUpdater, RuntimeUpdater
from lutris.search import GameSearch
from lutris.search_predicate import NotPredicate
from lutris.services.base import SERVICE_GAMES_LOADED, SERVICE_LOGIN, SERVICE_LOGOUT
from lutris.services.lutris import LutrisService, sync_media
from lutris.util import datapath
from lutris.util.busy import BUSY_STARTED, BUSY_STOPPED
from lutris.util.jobs import COMPLETED_IDLE_TASK, AsyncCall, schedule_at_idle
from lutris.util.library_sync import LOCAL_LIBRARY_UPDATED, LibrarySyncer
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import logger
from lutris.util.path_cache import MISSING_GAMES, add_to_path_cache
from lutris.util.strings import get_natural_sort_key, gtk_safe
from lutris.util.system import update_desktop_icons
from lutris.util.wine.wine import clear_wine_version_cache


@Gtk.Template(filename=os.path.join(datapath.get(), "ui", "lutris-window.ui"))
class LutrisWindow(Gtk.ApplicationWindow, DialogLaunchUIDelegate, DialogInstallUIDelegate):  # type:ignore[misc]
    """Handler class for main window signals."""

    default_view_type = "grid"
    default_width = 800
    default_height = 600

    __gtype_name__ = "LutrisWindow"
    games_stack: Gtk.Stack = Gtk.Template.Child()
    sidebar_revealer: Gtk.Revealer = Gtk.Template.Child()
    sidebar_scrolled: Gtk.ScrolledWindow = Gtk.Template.Child()
    game_revealer: Gtk.Revealer = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    search_filters_button: Gtk.MenuButton = Gtk.Template.Child()
    search_box: Gtk.Box = Gtk.Template.Child()
    add_game_button: Gtk.Button = Gtk.Template.Child()
    viewtype_button: Gtk.Button = Gtk.Template.Child()
    viewoptions_menubutton: Gtk.MenuButton = Gtk.Template.Child()
    mainoptions_menubutton: Gtk.MenuButton = Gtk.Template.Child()
    zoom_adjustment: Gtk.Adjustment = Gtk.Template.Child()
    blank_overlay: Gtk.Box = Gtk.Template.Child()
    viewtype_icon: Gtk.Image = Gtk.Template.Child()
    download_revealer: Gtk.Revealer = Gtk.Template.Child()
    game_view_spinner: Gtk.Spinner = Gtk.Template.Child()
    login_notification_revealer: Gtk.Revealer = Gtk.Template.Child()
    lutris_log_in_label: Gtk.Label = Gtk.Template.Child()
    version_notification_revealer: Gtk.Revealer = Gtk.Template.Child()
    version_notification_label: Gtk.Label = Gtk.Template.Child()

    def __init__(self, application=None, **kwargs) -> None:
        width = int(settings.read_setting("width") or self.default_width)
        height = int(settings.read_setting("height") or self.default_height)
        super().__init__(
            default_width=width,
            default_height=height,
            name="lutris",
            icon_name="net.lutris.Lutris",
            application=application,
            **kwargs,
        )
        update_desktop_icons()
        load_icon_theme()
        self.application = application
        self.threads_stoppers = []
        self.service = None
        self.search_timer_task = COMPLETED_IDLE_TASK
        self.filters = self.load_filters()
        self.game_search = None
        self.set_service(self.filters.get("service"))
        self.icon_type = self.load_icon_type()
        self.game_store = GameStore(self.service, self.service_media)
        self._game_store_generation = 0
        self.current_view = Gtk.Box()
        self.views = {}
        self._is_busy = False

        self.dynamic_categories_game_factories: dict[str, Callable[[], list]] = {
            "recent": self.get_recent_games,
            "missing": self.get_missing_games,
            "running": self.get_running_games,
            ".uncategorized": self.get_uncategorized_games,
        }
        self.sortable_dynamic_categories = {".uncategorized", "missing", "running"}

        self.connect("close-request", self.on_window_delete)
        self.connect("realize", self.on_load)
        self.connect("notify::visible", self.on_visible_changed)
        if settings.read_setting("maximized") == "True":
            self.maximize()
        self.init_template()

        self._init_actions()

        # Per-game progress functions for launch-status (e.g. umu runtime
        # downloads). Keyed by game id so we can retrieve the same function
        # across multiple status updates — DownloadQueue uses the function
        # object itself as the progress box key.
        self._launch_progress_functions: dict[str, ProgressBox.ProgressFunction] = {}

        # Since system-search-symbolic is already *right there* we'll try to pick some
        # other icon for the button that shows the search popover.
        filter_button_image = StockIconImage(
            ["filter-symbolic", "edit-find-replace-symbolic"],
            fallback_name="system-search-symbolic",
        )
        self.search_filters_button.set_child(filter_button_image)

        for header_button in (
            self.add_game_button,
            self.search_filters_button,
            self.viewtype_button,
            self.viewoptions_menubutton,
            self.mainoptions_menubutton,
        ):
            keep_square(header_button)
        self.filter_box_search_name = ""
        self._filter_popover = None

        # Setup Drag and drop (GTK 4 style)
        drop_target = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop_target.connect("drop", self.on_drag_drop)
        self.add_controller(drop_target)

        # Route unhandled typing on the window into the search entry (search-on-type).
        # Escape anywhere in the window clears the search via the entry's "stop-search" signal.
        self.search_entry.set_key_capture_widget(self)
        self.search_entry.connect("stop-search", self._on_search_stopped)

        # Search entry key press handler (GTK 4 style, replaces key-press-event signal)
        search_key_controller = Gtk.EventControllerKey()
        search_key_controller.connect("key-pressed", self.on_search_entry_key_press)
        self.search_entry.add_controller(search_key_controller)

        self.set_viewtype_icon(self.current_view_type)

        lutris_icon = Gtk.Image.new_from_icon_name("net.lutris.Lutris")
        lutris_icon.set_margin_end(3)

        self.sidebar = LutrisSidebar(self.application)
        self.sidebar.connect("selected-rows-changed", self.on_sidebar_changed)
        # "realize" is order sensitive- must connect after sidebar itself connects the same signal
        self.sidebar.connect("realize", self.on_sidebar_realize)
        self.sidebar_scrolled.set_child(self.sidebar)

        # This must wait until the selected-rows-changed signal is connected
        self.sidebar.initialize_rows()

        self.sidebar_revealer.set_reveal_child(self.side_panel_visible)
        self.sidebar_revealer.set_transition_duration(300)

        self.game_bar = None
        self.revealer_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.game_revealer.set_child(self.revealer_box)

        self.update_action_state()
        self.update_notification()

        BUSY_STARTED.register(self.on_busy_started)
        BUSY_STOPPED.register(self.on_busy_stopped)
        SERVICE_LOGIN.register(self.on_service_login)
        SERVICE_LOGOUT.register(self.on_service_logout)
        SERVICE_GAMES_LOADED.register(self.on_service_games_loaded)
        CATEGORIES_UPDATED.register(self.on_categories_updated)
        SAVED_SEARCHES_UPDATED.register(self.on_categories_updated)
        GAME_UPDATED.register(self.on_game_updated)
        GAME_STOPPED.register(self.on_game_stopped)
        GAME_INSTALLED.register(self.on_game_installed)
        GAME_UNHANDLED_ERROR.register(self.on_game_unhandled_error)
        GAME_LAUNCH_STATUS.register(self.on_game_launch_status)
        settings.SETTINGS_CHANGED.register(self.on_settings_changed)
        MISSING_GAMES.updated.register(self.update_missing_games_sidebar_row)
        LUTRIS_ACCOUNT_CONNECTED.register(self.on_lutris_account_connected)
        LUTRIS_ACCOUNT_DISCONNECTED.register(self.on_lutris_account_disconnected)
        LOCAL_LIBRARY_UPDATED.register(self.on_local_library_updated)

        # Finally trigger the initialization of the view here
        selected_category = settings.read_setting("selected_category", default="runner:all")
        self.sidebar.selected_category = selected_category.split(":", maxsplit=1) if selected_category else None

        schedule_at_idle(self.sync_library, delay_seconds=1.0)

    def show_controller_input(self, action):
        if not self.is_active():
            return

        # Mapping of controller event codes to actions
        match action:
            case "b":
                for game in self.application.get_running_games():
                    game.force_stop()
            case "a":
                if self.application.has_running_games:
                    return
                self._controller_activate()
            case "left_trigger":
                visible = self.sidebar_revealer.get_reveal_child()
                self.sidebar_revealer.set_reveal_child(not visible)
            case "left_bumper":
                self.sidebar.select_adjacent_row(-1)
            case "right_bumper":
                self.sidebar.select_adjacent_row(1)
            case "up":
                self._controller_move(-1, vertical=True)
            case "down":
                self._controller_move(1, vertical=True)
            case "left":
                self._controller_move(-1)
            case "right":
                self._controller_move(1)

    def _controller_move(self, direction, vertical=False):
        view = self.current_view
        if isinstance(view, GameListView):
            model = view.get_model()
            if not model:
                return
            cursor = view.get_cursor()
            path = cursor and cursor[0]
            if path is None:
                if direction < 0:
                    return
                row = 0
            else:
                row = path.get_indices()[0] + direction
            n = model.iter_n_children(None)
            if row < 0 or row >= n:
                return
            path = Gtk.TreePath(row)
            view.set_cursor(path)
        elif isinstance(view, GameGridView):
            model = view.get_model()
            if not model:
                return
            n = model.iter_n_children(None)
            cursor = view.get_cursor()
            current_path = cursor and cursor[1]
            if current_path:
                idx = current_path.get_indices()[0]
                if vertical:
                    n_cols = 1
                    for i in range(1, min(n, 100)):
                        if view.get_item_column(Gtk.TreePath(i)) == 0:
                            n_cols = i
                            break
                    row = idx + direction * n_cols
                else:
                    row = idx + direction
            elif direction >= 0:
                row = 0
            else:
                return
            if 0 <= row < n:
                path = Gtk.TreePath(row)
                view.unselect_all()
                view.set_cursor(path, None, False)
                view.select_path(path)
                view.scroll_to_path(path, False, 0.0, 0.0)
        view.grab_focus()

    # Activate the currently selected game.
    def _controller_activate(self):
        if self.application.has_running_games:
            return
        view = self.current_view
        if isinstance(view, GameListView):
            path, col = view.get_cursor()
            if path:
                view.row_activated(path, col)

        elif isinstance(view, GameGridView):
            selected = view.get_selected_items()
            if selected:
                view.item_activated(selected[0])

    def on_busy_started(self):
        self._is_busy = True
        self.update_busy_cursor()

    def on_busy_stopped(self):
        self._is_busy = False
        self.update_busy_cursor()

    def update_busy_cursor(self):
        """Applies the 'progress' cursor to this window if Lutris is busy."""
        set_cursor_by_name(self, "progress" if self._is_busy else None)

    def _init_actions(self):
        Action = namedtuple("Action", ("callback", "type", "enabled", "default", "accel"))
        Action.__new__.__defaults__ = (None, None, None, None, None)

        actions = {
            "add-game": Action(self.on_add_game_button_clicked),
            "preferences": Action(self.on_preferences_activate),
            "about": Action(self.on_about_clicked),
            "show-installed-only": Action(  # delete?
                self.on_show_installed_state_change,
                type="b",
                default=self.filter_installed,
                accel="<Primary>i",
            ),
            "toggle-viewtype": Action(self.on_toggle_viewtype),
            "toggle-badges": Action(
                self.on_toggle_badges,
                type="b",
                default=settings.read_bool_setting("hide_badges_on_icons"),
                accel="<Primary>p",
            ),
            "icon-type": Action(self.on_icontype_state_change, type="s", default=self.icon_type),
            "view-sorting": Action(
                self.on_view_sorting_state_change,
                type="s",
                default=self.view_sorting,
                enabled=lambda: self.is_view_sort_sensitive,
            ),
            "view-sorting-installed-first": Action(
                self.on_view_sorting_installed_first_change,
                type="b",
                default=self.view_sorting_installed_first,
                enabled=lambda: self.is_view_sort_sensitive,
            ),
            "view-reverse-order": Action(
                self.on_view_sorting_direction_change,
                type="b",
                default=self.view_reverse_order,
                enabled=lambda: self.is_view_sort_sensitive,
            ),
            "show-side-panel": Action(
                self.on_side_panel_state_change,
                type="b",
                default=self.side_panel_visible,
                accel="F9",
            ),
            "show-hidden-games": Action(
                self.on_show_hidden_clicked,
                enabled=lambda: self.is_show_hidden_sensitive,
                accel="<Primary>h",
            ),
            "open-search-filters": Action(self.on_open_search_filters, type="b", default=False),
            "open-forums": Action(lambda *x: open_uri("https://forums.lutris.net/")),
            "open-bug-tracker": Action(lambda *x: open_uri(settings.BUG_TRACKER_URL)),
            "open-discord": Action(lambda *x: open_uri("https://discord.gg/Pnt5CuY")),
            "donate": Action(lambda *x: open_uri("https://lutris.net/donate")),
            "kill-wine": Action(self.on_kill_wine),
        }

        self.actions = {}
        self.action_state_updaters = []
        app = self.props.application
        for name, value in actions.items():
            if not value.type:
                action = Gio.SimpleAction.new(name)
                action.connect("activate", value.callback)
            else:
                default_value = None
                param_type = None
                if value.default is not None:
                    default_value = GLib.Variant(value.type, value.default)
                if value.type != "b":
                    param_type = default_value.get_type()
                action = Gio.SimpleAction.new_stateful(name, param_type, default_value)
                action.connect("change-state", value.callback)
            self.actions[name] = action
            if value.enabled:

                def updater(action=action, value=value):
                    action.props.enabled = value.enabled()

                self.action_state_updaters.append(updater)
            self.add_action(action)
            if value.accel:
                app.set_accels_for_action("win." + name, [value.accel])

    def sync_library(self, force: bool = False) -> None:
        """Tasks that can be run after the UI has been initialized."""

        def on_library_synced(_result, error):
            """Sync media after the library is loaded"""
            if not error:
                AsyncCall(sync_media, None)

        if settings.read_bool_setting("library_sync_enabled", True):
            AsyncCall(LibrarySyncer().sync_local_library, on_library_synced if force else None, force=force)

    def update_action_state(self):
        """This invokes the functions to update the enabled states of all the actions
        which can be disabled."""
        for updater in self.action_state_updaters:
            updater()

    @property
    def service_media(self):
        return self.get_service_media(self.load_icon_type())

    @property
    def selected_category(self):
        return self.sidebar.selected_category

    def on_load(self, widget, data=None):
        """Finish initializing the view"""
        self._bind_zoom_adjustment()
        self.current_view.grab_focus()
        # We could have become busy before the window was loaded. GTK 4 keeps the cursor
        # as widget state rather than on a GdkWindow, so this is only a belt-and-braces
        # re-apply; setting it while unrealized already sticks.
        self.update_busy_cursor()

    def on_sidebar_realize(self, widget, data=None):
        """Grab the initial focus after the sidebar is initialized - so the view is ready."""
        self.current_view.grab_focus()

    def on_drag_drop(self, drop_target, value, x, y):
        """Handler for drop event (GTK 4 DropTarget "drop" signal)"""
        file_path = value.get_path()
        if file_path:
            dialog = ImportGameDialog([file_path], parent=self)
            dialog.present()
        return True

    def load_filters(self):
        """Load the initial filters when creating the view"""
        # The main sidebar-category filter will be populated when the sidebar row is selected, after this
        return {"installed": self.filter_installed}

    @property
    def is_show_hidden_sensitive(self) -> bool:
        """True if there are any hidden games to show."""
        return bool(
            self.sidebar.selected_category == ("category", ".hidden")
            or categories_db.get_game_ids_for_categories([".hidden"])
        )

    def on_show_hidden_clicked(self, action, value):
        """Hides or shows the hidden games"""
        hidden_category = "category", ".hidden"
        if self.sidebar.selected_category == hidden_category:
            if self.sidebar.previous_category:
                self.sidebar.selected_category = self.sidebar.previous_category
        else:
            self.sidebar.hidden_row.set_visible(True)
            self.sidebar.selected_category = hidden_category

    def on_open_search_filters(self, action, value):
        action.set_state(value)
        is_active = value.get_boolean()

        if not is_active:
            if self._filter_popover:
                self._filter_popover.popdown()
            return

        def on_filter_popover_closed(_popover):
            self.filter_box_search_name = filter_box.search_name
            self._filter_popover = None
            action.set_state(GLib.Variant("b", False))

        def on_saved(_box, search_name):
            def switch_to_saved_search():
                self.sidebar.selected_category = "saved_search", search_name
                self.search_entry.set_text("")

            if self._filter_popover:
                self._filter_popover.popdown()
            schedule_at_idle(switch_to_saved_search)

        try:
            search = self.get_game_search()
            new_search = saved_searches_db.SavedSearch(0, "", str(search))
            filter_box = SearchFiltersBox(saved_search=new_search, search_entry=self.search_entry)
            filter_box.set_size_request(600, -1)
        except Exception:
            logger.exception("Error creating SearchFiltersBox")
            action.set_state(GLib.Variant("b", False))
            return
        if self.filter_box_search_name:
            filter_box.search_name = self.filter_box_search_name
        filter_box.connect("saved", on_saved)
        self._filter_popover = Gtk.Popover(child=filter_box)
        self._filter_popover.set_parent(self.search_filters_button)
        self._filter_popover.connect("closed", on_filter_popover_closed)
        self._filter_popover.popup()

    @property
    def current_view_type(self):
        """Returns which kind of view is currently presented (grid or list)"""
        return settings.read_setting("view_type") or "grid"

    @property
    def filter_installed(self):
        return settings.read_bool_setting("filter_installed", False)

    @property
    def side_panel_visible(self):
        return settings.read_bool_setting("side_panel_visible", True)

    @property
    def show_tray_icon(self):
        """Setting to hide or show status icon"""
        return settings.read_bool_setting("show_tray_icon", False)

    @property
    def view_sorting(self) -> str:
        value = settings.read_setting("view_sorting") or "name"
        if value.endswith("_text"):
            value = value[:-5]
        return value

    @property
    def view_reverse_order(self) -> bool:
        return settings.read_bool_setting("view_reverse_order", False)

    @property
    def view_sorting_installed_first(self) -> bool:
        return settings.read_bool_setting("view_sorting_installed_first", True)

    @property
    def show_hidden_games(self) -> bool:
        return settings.read_bool_setting("show_hidden_games", False)

    @property
    def is_view_sort_sensitive(self):
        """True if the view sorting options will be effective; most dynamic categories ignore them."""
        dynamic = self.filters.get("dynamic_category")
        return dynamic not in self.dynamic_categories_game_factories or dynamic in self.sortable_dynamic_categories

    def get_sort_sensitive_properties(self) -> set[str]:
        """GameItem property names that, if changed, invalidate the current sort."""
        if self.is_view_sort_sensitive:
            if self.view_sorting == "name":
                return {"name", "sortname"}
            elif self.view_sorting == "year":
                return {"year"}
            elif self.view_sorting == "lastplayed":
                return {"lastplayed", "lastplayed_text"}
            elif self.view_sorting == "installed_at":
                return {"installed_at", "installed_at_text"}
            elif self.view_sorting == "playtime":
                return {"playtime", "playtime_text"}

        return set()

    def apply_view_sort(self, items, resolver=lambda i: i):
        """This sorts a list of items according to the view settings of this window;
        the items can be anything, but you can provide a lambda that provides a
        database game dictionary for each one; this dictionary carries the
        data we sort on (though any field may be missing).

        This sort always sorts installed games ahead of uninstalled ones, even when
        the sort is set to descending.

        This treats 'name' sorting specially, applying a natural sort so that
        'Mega slap battler 20' comes after 'Mega slap battler 3'."""
        sort_defaults = {
            "name": "",
            "year": 0,
            "lastplayed": 0.0,
            "installed_at": 0.0,
            "playtime": 0.0,
        }

        service = self.service
        view_sorting = self.view_sorting
        view_reverse_order = self.view_reverse_order
        view_sorting_installed_first = self.view_sorting_installed_first

        def get_sort_default(item):
            """Returns the default value to use when the value is missing; we may be able
            to extract this from the item.."""
            if view_sorting == "year" and service:
                service_year = service.get_game_release_date(item)
                service_year = convert_value(service_year)
                if service_year:
                    return service_year

            # Users may have obsolete view_sorting settings, so
            # we must tolerate them. We treat them all as blank.
            return sort_defaults.get(view_sorting, "")

        def convert_value(value):
            """Converts 'value' to the type required for the sort that is in use. Returns None if this
            can't be managed."""
            try:
                if not value:
                    return None
                if view_sorting == "name":
                    return str(value)
                if view_sorting == "year":
                    # Years can take many forms! We'll try to convert as best we can.
                    if isinstance(value, datetime):
                        return int(value.year)
                    else:
                        try:
                            return int(value)
                        except ValueError:
                            as_date = datetime.strptime(str(value), "%Y-%m-%d")
                            return int(as_date.year)
                else:
                    return float(value)
            except ValueError:
                return None  # unable to parse value?

        def extend_value(value):
            """Expands the value to sort by to a more complex form, for smarter sorting."""
            if view_sorting == "name":
                return get_natural_sort_key(value)
            if view_sorting == "year":
                contains_year = bool(value)
                if view_reverse_order:
                    contains_year = not contains_year
                return contains_year, value
            return value

        def get_sort_value(item):
            db_game = resolver(item)
            if not db_game:
                installation_flag = False
                value = None
            else:
                installation_flag = bool(db_game.get("installed"))

                # When sorting by name, check for a valid sortname first, then fall back
                # on name if valid sortname is not available.
                if view_sorting == "name":
                    value = db_game.get("sortname") or db_game.get("name")
                else:
                    value = db_game.get(view_sorting)

            value = convert_value(value) or get_sort_default(item)
            value = extend_value(value)

            if view_sorting_installed_first:
                # We want installed games to always be first, even in
                # a descending sort.
                if view_reverse_order:
                    installation_flag = not installation_flag
                if view_sorting == "name":
                    installation_flag = not installation_flag
                return installation_flag, value
            return value

        reverse = view_reverse_order if view_sorting == "name" else not view_reverse_order
        return sorted(items, key=get_sort_value, reverse=reverse)

    def get_running_games(self):
        """Return a list of currently running games"""
        games = games_db.get_games_by_ids(self.application.get_running_game_ids())
        return self.apply_view_sort(self.filter_games(games))

    def get_uncategorized_games(self):
        """Return a list of games not in any category"""
        games = self.filter_games(categories_db.get_uncategorized_games())
        return self.apply_view_sort(games)

    def get_missing_games(self):
        games = games_db.get_games_by_ids(MISSING_GAMES.missing_game_ids)
        return self.apply_view_sort(self.filter_games(games))

    def update_missing_games_sidebar_row(self) -> None:
        missing_games = self.get_missing_games()
        if missing_games:
            self.sidebar.missing_row.set_visible(True)
            if self.selected_category == ("dynamic_category", "missing"):
                self.update_store()
        else:
            missing_ids = MISSING_GAMES.missing_game_ids
            if missing_ids:
                logger.warning("Path cache out of date? (%s IDs missing)", len(missing_ids))
            self.sidebar.missing_row.set_visible(False)

    def get_recent_games(self):
        """Return a list of recently played games"""
        games = games_db.get_games(filters={"installed": "1"})
        games = self.filter_games(games)
        return sorted(games, key=lambda game: max(game["installed_at"] or 0, game["lastplayed"] or 0), reverse=True)

    def get_game_search(self):
        """Returns a game-search object for the current view settings and search text; this object
        is cached so that we need not re-parse the search if it has not changed."""
        text = self.filters.get("text") or ""
        if self.game_search is None or self.game_search.service != self.service or self.game_search.text != text:
            self.game_search = GameSearch(text, self.service)
        return self.game_search

    def filter_games(self, games, searches: Iterable[GameSearch] | None = None):
        """Filters a list of games according to the 'installed' and 'text' filters, if those are
        set. But if not, can just return games unchanged."""

        if searches is None:
            search = self.get_game_search()

            if self.filters.get("installed") and not search.has_component("installed"):
                search = search.with_predicate(search.get_installed_predicate(installed=True))

            category = self.filters.get("category") or "all"

            if category != ".hidden" and not search.has_component("hidden"):
                search = search.with_predicate(NotPredicate(search.get_category_predicate(".hidden")))

            searches = [search]

        to_apply = [search for search in searches if not search.is_empty]

        if not to_apply:
            return games

        def matches(game):
            for search in to_apply:
                if not search.matches(game):
                    return False
            return True

        return [game for game in games if matches(game)]

    def set_service(self, service_name):
        if self.service and self.service.id == service_name:
            return self.service
        if not service_name:
            self.service = None
            return
        try:
            self.service = services.SERVICES[service_name]()
        except KeyError:
            logger.error("Non existent service '%s'", service_name)
            self.service = None
        return self.service

    @staticmethod
    def combine_games(service_game, lutris_game):
        """Inject lutris game information into a service game"""
        if lutris_game and service_game["appid"] == lutris_game["service_id"]:
            for field in ("platform", "runner", "installed_at", "lastplayed", "playtime", "installed"):
                service_game[field] = lutris_game[field]
            service_game["year"] = service_game["year"] if "year" in service_game else lutris_game["year"]
        return service_game

    def get_service_games(self, service_id):
        """Return games for the service indicated."""
        service_games = ServiceGameCollection.get_for_service(service_id)
        for game in service_games:
            game["year"] = self.service.get_game_release_year(game)

        if service_id == "lutris":
            lutris_games = {g["slug"]: g for g in games_db.get_games()}
        else:
            lutris_games = {g["service_id"]: g for g in games_db.get_games(filters={"service": self.service.id})}

        return self.filter_games(
            [
                self.combine_games(game, lutris_games.get(game["appid"]))
                for game in self.apply_view_sort(service_games, lambda game: lutris_games.get(game["appid"]) or game)
            ]
        )

    def get_games_from_filters(self):
        service_id = self.filters.get("service")
        if service_id in services.SERVICES:
            if self.service.online and not self.service.is_authenticated():
                return []
            return self.get_service_games(service_id)
        if self.filters.get("dynamic_category") in self.dynamic_categories_game_factories:
            return self.dynamic_categories_game_factories[self.filters["dynamic_category"]]()

        search = self.get_game_search()
        category = self.filters.get("category") or "all"
        searches = [search]

        saved_search = self.filters.get("saved_search")
        if saved_search:
            saved_search_found = saved_searches_db.get_saved_search_by_name(saved_search)

            if saved_search_found:
                try:
                    searches.append(GameSearch(saved_search_found.search, service=None))
                    category = "all"
                except InvalidSearchTermError:
                    pass

        included = [category] if category != "all" else None
        excluded = (
            [".hidden"] if category != ".hidden" and not any(s for s in searches if s.has_component("hidden")) else []
        )
        category_game_ids = categories_db.get_game_ids_for_categories(included, excluded)

        filters = self.get_sql_filters()
        excludes = {}

        if self.filters.get("category") == "all" and "service" not in self.filters:
            excluded_services = set(
                s.casefold()
                for s in services.SERVICES.keys()
                if not settings.read_bool_setting(s + "_in_games_view", default=True, section="services")
            )
            if excluded_services:
                excludes["service"] = excluded_services

        games = games_db.get_games(filters=filters, excludes=excludes)
        games = self.filter_games([game for game in games if game["id"] in category_game_ids], searches=searches)
        return self.apply_view_sort(games)

    def get_sql_filters(self) -> dict[str, str]:
        """Return the current filters for the view"""
        sql_filters = {}
        if self.filters.get("runner"):
            sql_filters["runner"] = self.filters["runner"]
        if self.filters.get("platform"):
            sql_filters["platform"] = self.filters["platform"]
        if self.filters.get("installed") and not self.get_game_search().has_component("installed"):
            sql_filters["installed"] = "1"

        # We omit the "text" search here because SQLite does a fairly literal
        # search, which is accent sensitive. We'll do better with self.filter_games()
        return sql_filters

    def get_service_media(self, icon_type):
        """Return the ServiceMedia class used for this view"""
        service = self.service if self.service else LutrisService
        medias = service.medias
        if icon_type in medias:
            return medias[icon_type]()
        return medias[service.default_format]()

    def update_revealer(self, games=None):
        if games is not None:  # games can be an empty list!
            if self.game_bar:
                self.game_bar.unparent()
            if len(games) == 1 and games[0]:
                self.game_bar = GameBar(games[0], self.application, self)
                self.game_bar.connect("category-selected", self.on_game_bar_category_selected)
                self.game_bar.set_hexpand(True)
                self.revealer_box.append(self.game_bar)
            else:
                self.game_bar = None
        elif self.game_bar:
            # The game bar can't be destroyed here because the game gets unselected on Wayland
            # whenever the game bar is interacted with. Instead, we keep the current game bar open
            # when the game gets unselected, which is somewhat closer to what the intended behavior
            # should be anyway. Might require closing the game bar manually in some cases.
            pass
        if self.revealer_box.get_first_child():
            self.game_revealer.set_reveal_child(True)
        else:
            self.game_revealer.set_reveal_child(False)

    def on_game_bar_category_selected(self, _game_bar, category_name):
        self.sidebar.selected_category = ("user_category", category_name)

    def show_empty_label(self):
        """Display a label when the view is empty"""
        if self.service and self.service.online and not self.service.is_authenticated():
            self.show_label(_("Connect your %s account to access your games") % self.service.name)
            return

        filter_text = self.filters.get("text")
        has_uninstalled_games = games_db.get_game_count("installed", "0")
        if filter_text:
            if self.filters.get("category") == "favorite":
                self.show_label(_("Add a game matching '%s' to your favorites to see it here.") % filter_text)
            elif self.filters.get("category") == ".hidden":
                self.show_label(_("No hidden games matching '%s' found.") % filter_text)
            elif self.filters.get("installed") and has_uninstalled_games:
                self.show_label(
                    _("No installed games matching '%s' found. Press Ctrl+I to show uninstalled games.") % filter_text
                )
            else:
                self.show_label(_("No games matching '%s' found ") % filter_text)
        else:
            if self.filters.get("category") == "favorite":
                self.show_label(_("Add games to your favorites to see them here."))
            elif self.filters.get("category") == ".hidden":
                self.show_label(_("No games are hidden."))
            elif self.filters.get("installed") and has_uninstalled_games:
                self.show_label(_("No installed games found. Press Ctrl+I to show uninstalled games."))
            elif (
                not self.filters.get("runner")
                and not self.filters.get("service")
                and not self.filters.get("platform")
                and not self.filters.get("dynamic_category")
            ):
                self.show_splash()
            else:
                self.show_label(_("No games found"))

    def refresh_view(self):
        self.sidebar.update_rows()
        self.update_missing_games_sidebar_row()
        self.update_store()

    def update_store(self) -> None:
        service_id = self.filters.get("service")
        service = self.service
        service_media = self.service_media
        self._game_store_generation += 1
        generation = self._game_store_generation

        def make_game_store(games):
            game_store = GameStore(service, service_media)
            game_store.add_preloaded_games(games, service_id)
            return games, game_store

        def on_games_ready(games, error):
            if generation != self._game_store_generation:
                return  # no longer applicable, we got switched again!

            if error:
                raise error  # bounce any error against the backstop

            # Since get_games_from_filters() seems to be much faster than making a GameStore,
            # we defer the spinner to here, when we know how many games we will show. If there
            # are "many" we show a spinner while the store is built.
            if not games:
                self.show_empty_label()
            elif len(games) > 512:
                self.show_spinner()

            AsyncCall(make_game_store, apply_store, games)

        def apply_store(result, error):
            if generation != self._game_store_generation:
                return  # no longer applicable, we got switched again!

            if error:
                raise error  # bounce any error against the backstop

            games, game_store = result

            placeholder_text = self._get_search_placeholder_text(games)
            self.search_entry.set_placeholder_text(placeholder_text)

            for view in self.views.values():
                view.service = self.service

            GLib.idle_add(self.update_revealer)

            if self.game_store != game_store:
                self.game_store = game_store

                view_type = self.current_view_type

                if view_type in self.views:
                    view = self.views[view_type]
                    self.current_view = view
                    selected_ids = [view.get_game_id_for_path(p) for p in view.get_selected()]
                    view.set_game_store(self.game_store)
                    new_selection = [view.get_path_for_game_id(game_id) for game_id in selected_ids]
                    view.set_selected([p for p in new_selection if p is not None], scroll_into_view=True)

            if games:
                self.hide_overlay()
            else:
                self.show_empty_label()

            self.update_notification()

        AsyncCall(self.get_games_from_filters, on_games_ready)

    @staticmethod
    def _get_search_placeholder_text(games) -> str:
        if not games:
            return _("Search games")

        games_count = len(games)
        return ngettext("Search %d game", "Search %d games", games_count) % games_count

    def _bind_zoom_adjustment(self):
        """Bind the zoom slider to the supported banner sizes"""
        service = self.service if self.service else LutrisService
        icon_type = self.load_icon_type()
        self.zoom_adjustment.set_lower(0)
        self.zoom_adjustment.set_upper(len(service.medias) - 1)

        if icon_type not in service.medias:
            icon_type = service.default_format

        try:
            value = list(service.medias.keys()).index(icon_type)
        except ValueError:
            value = 0

        self.zoom_adjustment.props.value = value
        self.zoom_adjustment.connect("value-changed", self.on_zoom_changed)

    def on_zoom_changed(self, adjustment):
        """Handler for zoom modification"""
        media_index = round(adjustment.props.value)
        adjustment.props.value = media_index
        service = self.service if self.service else LutrisService
        media_services = list(service.medias.keys())
        if len(media_services) <= media_index:
            media_index = media_services.index(service.default_format)
        icon_type = media_services[media_index]
        if icon_type != self.icon_type:
            GLib.idle_add(self.save_icon_type, icon_type)

    def show_label(self, message):
        """Display a label in the middle of the UI"""
        self.show_overlay(Gtk.Label(label=message, hexpand=True))

    def show_splash(self):
        # The hints on the side sit next to the sidebar, with a bar alongside its list of services
        side_splash = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=100)
        side_splash.add_css_class("splash-hints")
        side_splash.set_halign(Gtk.Align.START)
        side_splash.set_valign(Gtk.Align.START)
        add_label = Gtk.Label(label=_("Click the <b>+</b> button to add a game."), use_markup=True, xalign=0.0)
        add_label.set_margin_start(14)
        add_label.set_margin_top(6)
        side_splash.append(add_label)
        services_box = Gtk.Box(spacing=13)
        services_box.set_size_request(-1, 156)
        services_box.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        services_box.append(Gtk.Label(label=_("Connect to services."), valign=Gtk.Align.START))
        side_splash.append(services_box)

        logo = Gtk.Image(file=os.path.join(datapath.get(), "media/logo.svg"), pixel_size=66)
        welcome_label = Gtk.Label(label=_("Welcome to\n<b>Lutris</b>"), use_markup=True, xalign=0.0)
        welcome_label.add_css_class("splash-title")
        welcome_box = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        welcome_box.append(logo)
        welcome_box.append(welcome_label)
        tagline_label = Gtk.Label(label=_("Play all your games in Linux"))
        tagline_label.add_css_class("splash-tagline")

        center_splash = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=30)
        center_splash.set_halign(Gtk.Align.CENTER)
        center_splash.set_valign(Gtk.Align.CENTER)
        center_splash.append(welcome_box)
        center_splash.append(tagline_label)
        center_splash.append(
            Gtk.Label(
                label=_("Add a game or connect to a service\nto begin using Lutris."),
                justify=Gtk.Justification.CENTER,
            )
        )

        splash_overlay = Gtk.Overlay()
        splash_overlay.set_overflow(Gtk.Overflow.HIDDEN)
        splash_overlay.set_hexpand(True)
        splash_overlay.set_vexpand(True)
        splash_overlay.set_child(Gtk.Box(hexpand=True, vexpand=True))
        splash_overlay.add_overlay(side_splash)
        splash_overlay.add_overlay(center_splash)
        splash_overlay.is_splash = True
        self.show_overlay(splash_overlay, Gtk.Align.FILL, Gtk.Align.FILL)

    def is_showing_splash(self):
        if self.blank_overlay.get_visible():
            return any(hasattr(c, "is_splash") for c in get_widget_children(self.blank_overlay))
        return False

    def show_spinner(self):
        # This is inconsistent, but we can't use the blank overlay for the spinner- it
        # won't reliably start as a child of blank_overlay. It seems like it fails if
        # blank_overlay has never yet been visible.
        # It works better if created up front and shown like this.
        self.game_view_spinner.start()
        self.game_view_spinner.set_visible(True)
        self.games_stack.set_visible(False)
        self.blank_overlay.set_visible(False)

    def show_overlay(self, widget, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL):
        """Display a widget in the blank overlay"""
        for child in get_widget_children(self.blank_overlay):
            self.blank_overlay.remove(child)
        self.blank_overlay.set_halign(halign)
        self.blank_overlay.set_valign(valign)
        self.blank_overlay.append(widget)
        self.blank_overlay.set_visible(True)
        self.games_stack.set_visible(False)
        self.game_view_spinner.set_visible(False)

    def hide_overlay(self):
        self.blank_overlay.set_visible(False)
        self.game_view_spinner.set_visible(False)
        self.games_stack.set_visible(True)
        for child in get_widget_children(self.blank_overlay):
            self.blank_overlay.remove(child)

    @property
    def view_type(self):
        """Return the type of view saved by the user"""
        view_type = settings.read_setting("view_type")
        if view_type in ["grid", "list"]:
            return view_type
        return self.default_view_type

    def _on_search_stopped(self, _entry):
        """Clear search and return focus to the view when Escape is pressed."""
        self.search_entry.set_text("")
        self.current_view.grab_focus()

    def load_icon_type(self):
        """Return the icon style depending on the type of view."""
        default_icon_types = {
            "icon_type_gridview": "coverart_med",
            "icon_type_listview": "banner",
        }
        base_key = "icon_type_%sview" % self.current_view_type
        setting_key = base_key
        if self.service and self.service.id != "lutris":
            setting_key += "_%s" % self.service.id
        self.icon_type = settings.read_setting(setting_key, default=default_icon_types.get(base_key, ""))
        return self.icon_type

    def save_icon_type(self, icon_type):
        """Save icon type to settings"""
        self.icon_type = icon_type
        setting_key = "icon_type_%sview" % self.current_view_type
        if self.service and self.service.id != "lutris":
            setting_key += "_%s" % self.service.id
        settings.write_setting(setting_key, self.icon_type)
        self.redraw_view()

    def redraw_view(self):
        """Completely reconstruct the main view"""
        if not self.game_store:
            logger.error("No game store yet")
            return

        view_type = self.current_view_type

        if view_type not in self.views:
            self.game_store = GameStore(self.service, self.service_media)
            if view_type == "grid":
                self.current_view = GameGridView(
                    self.game_store, hide_text=settings.read_bool_setting("hide_text_under_icons")
                )
            else:
                self.current_view = GameListView(self.game_store)

            self.current_view.connect("game-selected", self.on_game_selection_changed)
            self.current_view.connect("game-activated", self.on_game_activated)
            self.views[view_type] = self.current_view

        scrolledwindow = self.games_stack.get_child_by_name(view_type)

        if not scrolledwindow:
            scrolledwindow = Gtk.ScrolledWindow()
            self.games_stack.add_named(scrolledwindow, view_type)

        if not scrolledwindow.get_child():
            scrolledwindow.set_child(self.current_view)
            scrolledwindow.set_visible(True)

        self.update_view_settings()
        self.games_stack.set_visible_child_name(view_type)
        self.update_action_state()
        self.update_store()

    def rebuild_view(self, view_type):
        """Discards the view named by 'view_type' and if it is the current view,
        regenerates it. This is used to update view settings that can only be
        set during view construction, and not updated later."""
        if view_type in self.views:
            view = self.views[view_type]
            scrolledwindow = self.games_stack.get_child_by_name(view_type)
            scrolledwindow.set_child(None)
            del self.views[view_type]
            if self.current_view_type == view_type:
                self.redraw_view()
            # The view holds NotificationSource subscriptions that keep it alive;
            # drop them before unparenting so it can be garbage-collected.
            view.disconnect_notifications()
            view.unparent()

    def update_view_settings(self):
        if not self.current_view:
            return
        show_badges = settings.read_setting("hide_badges_on_icons") != "True"
        if self.current_view_type == "grid":
            # Suppress platform-badge clutter when already filtering by platform.
            self.current_view.show_badges = show_badges and not bool(self.filters.get("platform"))
        else:
            # The list view never shows platform badges — the platform filter
            # is irrelevant; just respect the user's preference for the
            # missing-game badge.
            self.current_view.show_badges = show_badges

    def set_viewtype_icon(self, view_type):
        self.viewtype_icon.set_from_icon_name("view-%s-symbolic" % view_type)

    def set_show_installed_state(self, filter_installed):
        """Shows or hide uninstalled games"""
        settings.write_setting("filter_installed", bool(filter_installed))
        self.filters["installed"] = filter_installed

    def update_notification(self):
        show_notification = (
            self.is_showing_splash()
            and not read_api_key()
            and not settings.read_bool_setting("dismissed_login_notification")
        )
        if show_notification:
            self.lutris_log_in_label.set_visible(True)
        self.login_notification_revealer.set_reveal_child(show_notification)

    @Gtk.Template.Callback()
    def on_lutris_log_in_label_activate_link(self, _label, _url):
        def on_connect_success(widget, _username):
            self.sync_library(force=True)

        self.login_notification_revealer.set_reveal_child(False)
        login_dialog = ClientLoginDialog(parent=self)
        login_dialog.connect("connected", on_connect_success)

    @Gtk.Template.Callback()
    def on_login_notification_close_button_clicked(self, _button):
        settings.write_setting("dismissed_login_notification", True)
        self.login_notification_revealer.set_reveal_child(False)

    @Gtk.Template.Callback()
    def on_version_notification_close_button_clicked(self, _button):
        dialog = QuestionDialog(
            {
                "title": _("Unsupported Lutris Version"),
                "question": _(
                    "This version of Lutris will no longer receive support on Github and Discord, "
                    "and may not interoperate properly with Lutris.net. Do you want to use it anyway?"
                ),
                "parent": self,
            }
        )

        if dialog.result == Gtk.ResponseType.YES:
            self.version_notification_revealer.set_reveal_child(False)
            runtime_versions = get_runtime_versions()
            if runtime_versions:
                client_version = runtime_versions.get("client_version")
                settings.write_setting("ignored_supported_lutris_version", client_version or "")

    def on_service_games_loaded(self, service):
        """Request a view update when service games are loaded"""
        self.update_store()

    def on_categories_updated(self):
        self.update_store()

    def save_window_state(self):
        """Saves the window's size and state as settings. GTK 4 keeps the default
        size at the unmaximized size, so it is the size to restore.
        Window position is not available in GTK 4 (compositor-managed)."""
        width, height = self.get_default_size()
        settings.write_setting("width", width)
        settings.write_setting("height", height)
        settings.write_setting("maximized", self.is_maximized())

    def restore_window_position(self):
        """Window positioning is managed by the compositor in GTK 4;
        applications can no longer place their own windows."""
        pass

    def on_service_login(self, service):
        self.update_notification()
        service.start_reload(self._service_reloaded_cb)
        return True

    def _service_reloaded_cb(self, error):
        if error:
            dialogs.display_error(error, parent=self)

    def on_service_logout(self, service):
        self.update_notification()
        if self.service and service.id == self.service.id:
            self.update_store()
        return True

    def on_lutris_account_connected(self):
        self.update_notification()
        self.sync_library(force=True)

    def on_lutris_account_disconnected(self):
        self.update_notification()

    def on_local_library_updated(self):
        self.redraw_view()

    def on_window_delete(self, *_args):
        # GTK 4 doesn't emit "hide" when a window closes, so save here too
        self.save_window_state()
        app = self.application
        if app.has_running_games:
            self.set_visible(False)
            return True
        if not self.is_download_queue_empty:
            self.set_visible(False)
            return True
        if app.has_tray_icon():
            self.set_visible(False)
            return True
        # Window is actually closing — stop cancellable threads now, since
        # `destroy` may not fire when the last window closes (app quits first).
        for stopper in self.threads_stoppers:
            stopper()

    def on_visible_changed(self, window, param):
        if self.application.tray:
            self.application.tray.update_present_menu()

    @Gtk.Template.Callback()
    def on_hide(self, *_args):
        self.save_window_state()

    @Gtk.Template.Callback()
    def on_show(self, *_args):
        self.restore_window_position()

    def on_preferences_activate(self, *_args):
        """Callback when preferences is activated."""
        self.application.show_window(PreferencesDialog, parent=self)

    def on_show_installed_state_change(self, action, value):
        """Callback to handle uninstalled game filter switch"""
        action.set_state(value)
        self.set_show_installed_state(value.get_boolean())
        self.update_store()

    @Gtk.Template.Callback()
    def on_search_entry_changed(self, entry):
        """Callback for the search input keypresses"""
        if not entry.has_focus():
            GLib.idle_add(self._focus_search_entry)
        self.search_timer_task.unschedule()
        self.filters["text"] = entry.get_text().strip()
        self.search_timer_task = schedule_at_idle(self.update_store, delay_seconds=0.5)

    def _focus_search_entry(self):
        self.search_entry.grab_focus()
        return False

    def on_search_entry_key_press(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Down:
            if self.current_view_type == "grid" and self.game_bar:
                # The game_bar can otherwise snatch focus back and confuse
                # grid selection. It's automatically reopened when needed.
                self.game_bar.unparent()
            self.current_view.set_selected([0], scroll_into_view=True)
            self.current_view.grab_focus()

    def on_kill_wine(self, *_args):
        """Callback to kill all Wine processes after confirmation."""
        dlg = dialogs.QuestionDialog(
            {
                "title": _("Kill all Wine processes"),
                "question": _(
                    "This will kill <b>all</b> Wine processes on the system, "
                    "including any not launched by Lutris.\n\n"
                    "Are you sure you want to continue?"
                ),
                "parent": self,
            }
        )
        if dlg.result == dlg.YES:
            from lutris.util.wine.wine import kill_all_wine_processes  # noqa: PLC0415

            kill_all_wine_processes()

    def on_about_clicked(self, *_args):
        """Open the about dialog."""
        dialogs.AboutDialog(parent=self)

    def on_game_unhandled_error(self, _game: Game, error: BaseException) -> None:
        """Called when a game has sent the 'game-error' signal"""

        error_handler = get_error_handler(type(error))
        error_handler(error, self)

    def on_add_game_button_clicked(self, *_args):
        """Add a new game manually with the AddGameDialog."""
        self.application.show_window(AddGamesWindow, parent=self)
        return True

    def on_toggle_viewtype(self, *args):
        view_type = "list" if self.current_view_type == "grid" else "grid"
        logger.debug("View type changed to %s", view_type)
        self.set_viewtype_icon(view_type)
        settings.write_setting("view_type", view_type)
        self.redraw_view()
        self._bind_zoom_adjustment()

    def on_icontype_state_change(self, action, value):
        action.set_state(value)
        self.save_icon_type(value.get_string())

    def on_view_sorting_state_change(self, action, value):
        self.actions["view-sorting"].set_state(value)
        value = str(value).strip("'")
        settings.write_setting("view_sorting", value)
        self.update_store()

    def on_view_sorting_direction_change(self, action, value):
        self.actions["view-reverse-order"].set_state(value)
        settings.write_setting("view_reverse_order", bool(value))
        self.update_store()

    def on_view_sorting_installed_first_change(self, action, value):
        self.actions["view-sorting-installed-first"].set_state(value)
        settings.write_setting("view_sorting_installed_first", bool(value))
        self.update_store()

    def on_side_panel_state_change(self, action, value):
        """Callback to handle side panel toggle"""
        action.set_state(value)
        side_panel_visible = value.get_boolean()
        settings.write_setting("side_panel_visible", bool(side_panel_visible))
        self.sidebar_revealer.set_reveal_child(side_panel_visible)

    def on_sidebar_changed(self, widget):
        """Handler called when the selected element of the sidebar changes"""
        for filter_type in ("category", "dynamic_category", "saved_search", "service", "runner", "platform"):
            if filter_type in self.filters:
                self.filters.pop(filter_type)

        row_type, row_id = widget.selected_category
        if row_type == "user_category":
            row_type = "category"
        self.filters[row_type] = row_id

        service_name = self.filters.get("service")
        self.set_service(service_name)
        self._bind_zoom_adjustment()
        self.redraw_view()

        if row_type != "category" or row_id != ".hidden":
            self.sidebar.hidden_row.set_visible(False)

        if not MISSING_GAMES.is_initialized or (row_type == "dynamic_category" and row_id == "missing"):
            MISSING_GAMES.update_all_missing()

    def on_game_selection_changed(self, view, selection):
        game_ids = [view.get_game_id_for_path(path) for path in selection]

        games = []
        for game_id in game_ids:
            if self.service:
                game = ServiceGameCollection.get_game(self.service.id, game_id)
            else:
                game = games_db.get_game_by_field(game_id, "id")

            # There can be no game found if you are removing a game; it will
            # still have a selected icon in the UI just long enough to get here.
            if game:
                games.append(game)

        GLib.idle_add(self.update_revealer, games)
        return False

    def on_toggle_badges(self, _widget, _data):
        """Event handler to toggle badge visibility"""
        state = settings.read_setting("hide_badges_on_icons").lower() == "true"
        settings.write_setting("hide_badges_on_icons", not state)
        self.on_settings_changed(None, not state, "hide_badges_on_icons")

    def on_settings_changed(self, setting_key, new_value, section):
        if section == "lutris" and setting_key == "hide_text_under_icons":
            self.rebuild_view("grid")
        elif section == "services" and setting_key.endswith("_in_games_view"):
            self.update_store()
        else:
            self.update_view_settings()
        self.update_notification()
        return True

    def is_game_displayed(self, game):
        """Return whether a game should be displayed on the view"""
        row = self.sidebar.get_selected_row()

        if row:
            # Stopped games do not get displayed on the running page
            if row.type == "dynamic_category" and row.id == "running" and game.state == game.STATE_STOPPED:
                return False

            # If the update took the row out of this view's category, we'll need
            # to update the view to reflect that.
            search = self.get_game_search()
            enforce_hidden = not search.has_component("hidden")
            if row.type == "dynamic_category" and row.id in ("recent", "missing"):
                if enforce_hidden and ".hidden" in game.get_category_names():
                    return False
            elif row.type in ("category", "user_category", "saved_search"):
                categories = game.get_category_names()
                if enforce_hidden and row.id != ".hidden" and ".hidden" in categories:
                    return False

                if row.id != "all" and row.id not in categories:
                    return False

        return True

    def on_game_updated(self, game):
        """Updates an individual entry in the view when a game is updated"""
        add_to_path_cache(game)
        self.update_action_state()

        if self.service:
            db_game = self.service.get_service_db_game(game)
        else:
            db_game = games_db.get_game_by_field(game.id, "id")

            if db_game and not self.is_game_displayed(game) and "id" in db_game:
                self.game_store.remove_game(db_game["id"])
                return True

        if db_game:
            updated_properties = self.game_store.update(db_game)
            sensitive_properties = self.get_sort_sensitive_properties()
            if updated_properties is None or not sensitive_properties.isdisjoint(updated_properties):
                self.update_store()

        return True

    def on_game_stopped(self, game: Game) -> None:
        """Updates the game list when a game stops; this keeps the 'running' page updated."""
        selected_row = self.sidebar.get_selected_row()
        # Only update the running page- we lose the selected row when we do this,
        # but on the running page this is okay.
        if isinstance(selected_row, SidebarRow) and selected_row.id == "running":
            self.game_store.remove_game(game.id)
        self._launch_progress_functions.pop(game.id, None)

    def on_game_launch_status(self, game: Game) -> None:
        """Mirror a game's launch_status into the download queue as a pulsing
        progress box — used for umu runtime setup (GE-Proton downloads, etc.)
        so the user has feedback while the game appears stuck in 'Launching'."""
        if not game.launch_status:
            # The progress function will return ProgressInfo.ended() on its
            # next poll, which removes the box; nothing to do here beyond
            # dropping our reference so we don't hang on to stopped games.
            self._launch_progress_functions.pop(game.id, None)
            return

        progress_function = self._launch_progress_functions.get(game.id)
        if progress_function is None:

            def progress_function() -> ProgressInfo:
                if not game.launch_status:
                    return ProgressInfo.ended()
                return ProgressInfo(progress=None, label_markup=gtk_safe(game.launch_status))

            self._launch_progress_functions[game.id] = progress_function

        box = self.download_queue.add_progress_box(progress_function)
        # Force an immediate repaint so the user sees the latest umu message
        # instead of waiting up to 0.5s for the next poll.
        box.update_progress()

    def on_game_installed(self, game):
        self.sync_library()

    def on_game_removed(self):
        """Simple method used to refresh the view"""
        self.refresh_view()
        return True

    def on_game_activated(self, _view, game_id):
        """Handles view activations (double click, enter press)"""
        if self.service:
            logger.debug("Looking up %s game %s", self.service.id, game_id)
            db_game = games_db.get_game_for_service(self.service.id, game_id)

            if db_game and db_game["installed"]:
                game_id = db_game["id"]
            else:
                game_id = self.service.install_by_id(game_id)

        if game_id:
            game = Game(game_id)
            if game.is_installed:
                game.launch(launch_ui_delegate=self)
            else:
                game.install(launch_ui_delegate=self)

    @property
    def is_download_queue_empty(self) -> bool:
        """True if the download queue has no active operations, or has not been created yet."""
        queue = cast(DownloadQueue | None, self.download_revealer.get_child())
        return not queue or queue.is_empty

    @property
    def download_queue(self) -> DownloadQueue:
        queue = cast(DownloadQueue, self.download_revealer.get_child())
        if not queue:
            queue = DownloadQueue(self.download_revealer)
            self.download_revealer.set_child(queue)
        return queue

    def start_runtime_updates(self, force_updates: bool) -> None:
        """Starts the process of applying runtime updates, asynchronously. No UI appears until
        we can determine that there are updates to perform."""

        def create_runtime_updater():
            """This function runs on a worker thread and decides what component updates are
            required; we do this on a thread because it involves hitting the Lutris.net website,
            which can easily block."""
            runtime_updater = RuntimeUpdater(force=force_updates)
            component_updaters = runtime_updater.create_component_updaters()
            runner_updaters = runtime_updater.create_runner_updaters()
            supported_client_version = runtime_updater.check_client_versions()
            return component_updaters, runner_updaters, runtime_updater, supported_client_version

        def create_runtime_updater_cb(result, error):
            """Picks up the component updates when we know what they are, and begins the installation.
            This must be done on the main thread, since it updates the UI. This would be so much less
            ugly with asyncio, but here we are."""
            if error:
                logger.exception("Failed to obtain updates from Lutris.net: %s", error)
            else:
                component_updaters, runner_updaters, runtime_updater, supported_client_version = result

                # TODO: The notification is too big, too low contrast, rounded corners.
                if supported_client_version and not LINUX_SYSTEM.is_flatpak():
                    markup = _(
                        "Lutris %s is no longer supported. "
                        + '<a href="https://lutris.net/downloads/">Download %s here!</a>'
                    )
                    markup = markup % (settings.VERSION, supported_client_version)
                    self.version_notification_label.set_label(markup)
                    self.version_notification_revealer.set_reveal_child(True)

                component_updaters += self.confirm_runner_updates(runner_updaters)
                if component_updaters:
                    self.install_runtime_component_updates(component_updaters, runtime_updater)
                else:
                    logger.debug("Runtime up to date")

        AsyncCall(create_runtime_updater, create_runtime_updater_cb)

    def confirm_runner_updates(self, runner_updaters: list[RunnerUpdater]) -> list[ComponentUpdater]:
        """Returns the runner updates to install. Updates that replace an install made straight
        into the runners directory are only returned if the user agrees to them, as that
        install may hold configuration or saves; the user chooses whether to keep a backup.
        Declined updates are not offered again until a newer build is available."""
        legacy_updaters = [u for u in runner_updaters if u.replaces_legacy_install]
        confirmed_updaters: list[ComponentUpdater] = [u for u in runner_updaters if not u.replaces_legacy_install]
        if not legacy_updaters:
            return confirmed_updaters

        backup_check = Gtk.CheckButton(label=_("Keep a backup of the current installations"), active=True)
        dialog = QuestionDialog(
            {
                "parent": self,
                "title": _("Update runners?"),
                "question": _(
                    "New builds are available for these runners:\n\n%s\n\n"
                    "They replace the current installations, whose folders may contain "
                    "your configuration or saved games."
                )
                % gtk_safe(", ".join(u.name for u in legacy_updaters)),
                "widgets": [backup_check],
            }
        )
        if dialog.result != QuestionDialog.YES:
            for updater in legacy_updaters:
                updater.ignore()
            return confirmed_updaters

        for updater in legacy_updaters:
            updater.backup_legacy = backup_check.get_active()
        return [*confirmed_updaters, *legacy_updaters]

    def install_runtime_component_updates(
        self,
        updaters: list[ComponentUpdater],
        runtime_updater: RuntimeUpdater,
        completion_function: DownloadQueue.CompletionFunction = None,
        error_function: DownloadQueue.ErrorFunction = None,
    ) -> bool:
        """Installs a list of component updates. This displays progress bars
        in the sidebar as it installs updates, one at a time."""

        queue = self.download_queue
        operation_names = [f"component_update:{u.name}" for u in updaters]

        def install_updates():
            for updater in updaters:
                updater.install_update(runtime_updater)
            for updater in updaters:
                updater.join()

            # better safe than sorry - there are Proton builds outside our control
            clear_wine_version_cache()

        def on_complete(result):
            # Downloaded icons may have just landed in the icon theme search path;
            # force a rescan so StockIconImage's "changed" handler re-runs and
            # widgets showing fallbacks pick up the real icons. GTK 4 dropped
            # Gtk.IconTheme.rescan_if_needed(); re-assigning the search path
            # has the same effect (invalidates the lookup cache and emits
            # "changed").
            display = Gdk.Display.get_default()
            if display is not None:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                icon_theme.set_search_path(icon_theme.get_search_path())
            if completion_function is not None:
                completion_function(result)

        return queue.start_multiple(
            install_updates,
            (u.get_progress for u in updaters),
            completion_function=on_complete,
            error_function=error_function,
            operation_names=operation_names,
        )


def _handle_esynclimiterror(error: EsyncLimitError, parent: Gtk.Window) -> None:
    message = _(
        "Your limits are not set correctly."
        " Please increase them as described here:"
        " <a href='https://github.com/lutris/docs/blob/master/HowToEsync.md'>"
        "How-to:-Esync (https://github.com/lutris/docs/blob/master/HowToEsync.md)</a>"
    )
    ErrorDialog(error, message_markup=message, parent=parent)


register_error_handler(EsyncLimitError, _handle_esynclimiterror)
