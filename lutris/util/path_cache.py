"""Keep track of game executables' presence"""

import json
import os
import time

from lutris import settings
from lutris.database.games import get_games
from lutris.game import GAME_START, GAME_UPDATED, Game
from lutris.gui.widgets import NotificationSource
from lutris.util import cache_single
from lutris.util.jobs import AsyncCall
from lutris.util.log import logger

GAME_PATH_CACHE_PATH = os.path.join(settings.CACHE_DIR, "game-paths.json")


def _ensure_cache_dir():
    cache_dir = os.path.dirname(GAME_PATH_CACHE_PATH)
    if cache_dir and not os.path.isdir(cache_dir):
        os.makedirs(cache_dir, exist_ok=True)


def _write_path_cache(cache):
    _ensure_cache_dir()
    temp_path = GAME_PATH_CACHE_PATH + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as cache_file:
            json.dump(cache, cache_file, indent=2)
        os.replace(temp_path, GAME_PATH_CACHE_PATH)
    finally:
        if os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def get_game_paths():
    game_paths = {}
    all_games = get_games(filters={"installed": 1})
    for db_game in all_games:
        if db_game.get("runner") in ("steam", "web"):
            continue
        game = Game(db_game["id"])
        path = game.get_path_from_config()
        if not path:
            continue
        game_paths[db_game["id"]] = path
    return game_paths


def build_path_cache(recreate=False):
    """Generate a new cache path"""
    if os.path.exists(GAME_PATH_CACHE_PATH) and not recreate:
        return
    start_time = time.time()
    _write_path_cache(get_game_paths())
    end_time = time.time()
    get_path_cache.cache_clear()
    logger.debug("Game path cache built in %0.2f seconds", end_time - start_time)


def add_to_path_cache(game):
    """Add or update the path of a game in the cache; a game that is not installed
    has no place in it, and is removed."""
    current_cache = read_path_cache()
    if not game.is_installed:
        if game.id in current_cache:
            remove_from_path_cache(game)
        return
    logger.debug("Adding %s to path cache", game)
    path = game.get_path_from_config()
    if not path:
        logger.warning("No path for %s", game)
        return
    current_cache[game.id] = path
    _write_path_cache(current_cache)
    get_path_cache.cache_clear()


@cache_single
def get_path_cache():
    """Return the contents of the path cache file; this
    dict is cached, so do not modify it."""
    return read_path_cache()


def read_path_cache():
    """Read the contents of the path cache file, and does not cache it."""
    try:
        with open(GAME_PATH_CACHE_PATH, encoding="utf-8") as cache_file:
            try:
                return json.load(cache_file)
            except json.JSONDecodeError:
                return {}
    except FileNotFoundError:
        return {}


def remove_from_path_cache(game):
    logger.debug("Removing %s from path cache", game)
    current_cache = read_path_cache()
    if game.id not in current_cache:
        logger.warning("Game %s (id=%s) not in cache path", game, game.id)
        return
    del current_cache[game.id]
    _write_path_cache(current_cache)
    get_path_cache.cache_clear()


class MissingGames:
    """This class is a singleton that holds a set of game-ids for games whose directories
    are missing. It is updated on a background thread, but there's a NotificationSource ('updated')
    that fires when that thread has made changes and exited, so that the UI cab update then."""

    def __init__(self):
        self.updated = NotificationSource()
        self.missing_game_ids = set()
        self._update_running = None
        # Bulk checks via update_all_missing() are too expensive to run for
        # large libraries on each event, so re-check just the affected game
        # whenever its metadata changes (install, move, category edit, etc.)
        # or it's about to launch — those are the moments where a stale
        # missing flag would actually mislead the user.
        GAME_UPDATED.register(self._on_game_event)
        GAME_START.register(self._on_game_event)

    def _on_game_event(self, game: Game) -> None:
        # A game that is not installed can't be missing, even though its directory
        # is gone; uninstalling it fires GAME_UPDATED.
        if not game.is_installed:
            if game.id in self.missing_game_ids:
                self.missing_game_ids.discard(game.id)
                self.updated.fire()
            return
        # Read the live path off the Game rather than the cached cache —
        # add_to_path_cache() is itself a GAME_UPDATED handler, so the
        # cache may not have been refreshed yet when this fires.
        self.update_one_missing(game.id, path=game.get_path_from_config())

    @property
    def is_initialized(self):
        """True if the missing games have ever been updated."""
        return self._update_running is not None

    def update_all_missing(self) -> None:
        """This starts the check for all games; the actual list of game-ids will be obtained
        on the worker thread, and this method will start it."""

        if not self._update_running:
            self._update_running = True
            AsyncCall(self._update_missing_games, self._update_missing_games_cb)

    def update_one_missing(self, game_id: str, path: str | None = None) -> None:
        """Recheck a single game's missing status synchronously and fire
        ``updated`` if it changed. One ``stat()`` per call, so safe to
        invoke from frequently-firing notifications like GAME_UPDATED.

        ``path`` lets callers that already have the game's live path
        (e.g. from ``Game.get_path_from_config()``) pass it directly,
        avoiding a stale read of the path cache."""
        path = path or get_path_cache().get(game_id)
        if self._apply_missing_status(game_id, path):
            self.updated.fire()

    def _apply_missing_status(self, game_id: str, path: str | None) -> bool:
        """Update ``missing_game_ids`` for one game given its current path,
        and return True if the membership changed. A falsy path means we
        can't tell, so the membership is left as-is."""
        if not path:
            return False
        old_status = game_id in self.missing_game_ids
        new_status = not os.path.exists(path)
        if old_status == new_status:
            return False
        if new_status:
            self.missing_game_ids.add(game_id)
        else:
            self.missing_game_ids.discard(game_id)
        return True

    def _update_missing_games(self):
        """This is the method that runs on the worker thread; it checks each game given
        and returns True if any changes to missing_game_ids was made."""

        logger.debug("Checking for missing games")

        # The cache can hold games that have since been uninstalled
        installed_ids = {str(db_game["id"]) for db_game in get_games(filters={"installed": 1})}
        changed = False
        for game_id, path in get_path_cache().items():
            if game_id not in installed_ids:
                if game_id in self.missing_game_ids:
                    self.missing_game_ids.discard(game_id)
                    changed = True
            elif self._apply_missing_status(game_id, path):
                changed = True
        return changed

    def _update_missing_games_cb(self, changed, error):
        self._update_running = False

        if error:
            logger.exception("Unable to detect missing games: %s", error)
        elif changed:
            self.updated.fire()


MISSING_GAMES = MissingGames()
