import json
import time
from collections import defaultdict
from typing import Literal, overload

from lutris import settings
from lutris.api import read_api_key
from lutris.database.categories import (
    add_category,
    add_game_to_category,
    get_all_games_categories,
    get_categories,
    remove_category_from_game,
)
from lutris.database.games import DbGameDict, add_game, delete_game, get_games, get_games_where
from lutris.game import Game
from lutris.gui.widgets import NotificationSource
from lutris.util import http
from lutris.util.log import logger
from lutris.util.merge_games import merge_library_data

LIBRARY_URL = settings.SITE_URL + "/api/users/library"
DUPLICATES_MERGED_SETTING = "library_duplicates_merged"
LOCAL_LIBRARY_SYNCING = NotificationSource()
LOCAL_LIBRARY_SYNCED = NotificationSource()
LOCAL_LIBRARY_UPDATED = NotificationSource()
_IS_LOCAL_LIBRARY_SYNCING = False


def is_local_library_syncing():
    """True if the library is syncing now; attempting to sync again will do nothing if so."""
    # This provides access to the mutable global _IS_LOCAL_LIBRARY_SYNCING in a safer
    # way; if you just import the global directly you get a copy of its current state at import
    # time which is not very useful.
    return _IS_LOCAL_LIBRARY_SYNCING


class LibrarySyncer:
    def __init__(self):
        self.categories = self._load_categories()
        self.category_ids = self._load_categories(reverse=True)
        self.games_categories = get_all_games_categories()

    # Overload when True is explicitly passed as the second parameter
    @overload
    def _load_categories(self, reverse: Literal[True]) -> dict[str, int]:
        pass

    # Overload when False is explicitly passed as the second parameter
    @overload
    def _load_categories(self, reverse: Literal[False]) -> dict[int, str]:
        pass

    # Overload when the second parameter is omitted completely
    @overload
    def _load_categories(self) -> dict[int, str]:
        pass

    def _load_categories(self, reverse=False):
        """Create a mapping of category ID to name or name to ID if reverse is used"""
        return {c.id: c.name for c in get_categories()} if not reverse else {c.name: c.id for c in get_categories()}

    def _get_request(self, since=None):
        """Return a request object and ensures authentication to the Lutris API"""
        credentials = read_api_key()
        if not credentials:
            return
        url = LIBRARY_URL
        if since:
            url += "?since=%s" % since
        return http.Request(
            url,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Token " + credentials["token"],
            },
        )

    def _make_game_key(self, game):
        """Create a unique-ish key used to discriminate between games"""
        return (
            game["slug"],
            game["runner"] or "",
            game["platform"] or "",
            game["service"] or "",
        )

    def _get_game(self, remote_game) -> Game | None:
        """Return a Game instance from a remote API record"""
        conditions = {"slug": remote_game["slug"]}
        for cond_key in ("runner", "platform", "service"):
            if remote_game[cond_key]:
                conditions[cond_key] = remote_game[cond_key]
        pga_game = get_games_where(**conditions)
        if len(pga_game) == 0:
            logger.error("No game found for %s", remote_game["slug"])
            return None
        if len(pga_game) > 1:
            logger.error("More than one game found for %s", remote_game["slug"])
            return None
        pga_game = pga_game[0]
        return Game(pga_game["id"])

    def _create_new_game(self, remote_game):
        """Create a new local game from a remote record"""
        logger.info("Create %s", remote_game["slug"])
        game_id = add_game(
            name=remote_game["name"],
            slug=remote_game["slug"],
            runner=remote_game["runner"],
            platform=remote_game["platform"],
            lastplayed=remote_game["lastplayed"],
            playtime=remote_game["playtime"],
            service=remote_game["service"],
            service_id=remote_game["service_id"],
            installed=0,
        )
        for category in remote_game["categories"]:
            self._ensure_category(category)
            add_game_to_category(game_id, self.category_ids[category], no_signal=True)

    def _ensure_category(self, category):
        """Make sure a given category exists in the database, create it if not"""
        if category not in self.categories.values():
            add_category(category, "", no_signal=True)
            self.categories = self._load_categories()
            self.category_ids = self._load_categories(reverse=True)

    def _update_categories(self, game: Game, remote_game: dict):
        """Update the categories of a local game"""
        game_categories: list[str] = game.get_categories()
        remote_categories: list[str] = remote_game["categories"]
        for category in game_categories:
            if category not in remote_categories and category in self.category_ids:
                remove_category_from_game(game.id, self.category_ids[category], no_signal=True)
        for category in remote_categories:
            if category not in game_categories:
                self._ensure_category(category)
                add_game_to_category(game.id, self.category_ids[category], no_signal=True)

    def _db_game_to_api(self, db_game):
        """Serialize DB game entry to a payload compatible with the API"""
        categories = [self.categories[cat_id] for cat_id in self.games_categories.get(db_game["id"], [])]
        return {
            "name": db_game["name"],
            "slug": db_game["slug"],
            "runner": db_game["runner"] or "",
            "platform": db_game["platform"] or "",
            "playtime": "%0.5f" % (db_game["playtime"] or 0),
            "lastplayed": db_game["lastplayed"] or 0,
            "service": db_game["service"] or "",
            "service_id": db_game["service_id"] or "",
            "categories": categories,
        }

    @staticmethod
    def _is_unmodified_record(db_game: DbGameDict) -> bool:
        """True if an entry holds nothing but what _create_new_game() writes. Such an entry only says
        that the game is in the remote library; there is no install or setting to lose with it."""
        return not any(
            db_game[field]
            for field in (
                "installed",
                "installer_slug",
                "configpath",
                "directory",
                "sortname",
                "year",
                "notes",
                "has_custom_banner",
                "has_custom_icon",
                "has_custom_coverart_big",
            )
        )

    def _merge_duplicate_records(self) -> bool:
        """Merge the duplicates that older versions created when the remote library had several records
        for one game, for instance from computers using different runners.

        Returns True if any were merged."""
        games_by_title = defaultdict(list)
        for db_game in get_games():
            # An entry with another name doesn't look like a duplicate, and the name could be the user's
            games_by_title[(db_game["slug"], db_game["name"])].append(db_game)

        any_merged = False
        for db_games in games_by_title.values():
            # Start with what must stay, as later entries are merged into earlier ones: entries that are
            # more than a record, then records that know which store has the game, then the oldest.
            db_games.sort(
                key=lambda game: (
                    self._is_unmodified_record(game),
                    not game["service"],
                    not game["service_id"],
                    int(game["id"]),
                )
            )
            kept_games: list[DbGameDict] = []
            for db_game in db_games:
                target = None
                if self._is_unmodified_record(db_game):
                    # The same game from two stores is two purchases, not a duplicate. A record from a store
                    # also stays next to a game without one: merging would lose the link to the store, and
                    # adding the link to a game that was installed another way would change how it works.
                    # For instance, Lutris would start syncing its saves with GOG.
                    target = next(
                        (
                            kept
                            for kept in kept_games
                            if not db_game["service"]
                            or (
                                kept["service"] == db_game["service"]
                                # The remote library doesn't always know the ID the game has in the store
                                and (not db_game["service_id"] or kept["service_id"] == db_game["service_id"])
                            )
                        ),
                        None,
                    )
                if not target:
                    kept_games.append(db_game)
                    continue
                logger.info("Merging duplicate library entry %s of %s", db_game["id"], db_game["slug"])
                merge_library_data(Game(db_game["id"]), Game(target["id"]))
                # The remote record stays, but the sync ignores it while a local game has its slug
                delete_game(db_game["id"])
                any_merged = True
        return any_merged

    def _db_games_to_api(self, db_games, since=None):
        """Serialize a collection of games to API format, optionally filtering by date"""
        payload = []
        for db_game in db_games:
            lastplayed = db_game["lastplayed"] or 0
            installed_at = db_game["installed_at"] or 0

            if since and lastplayed < since and installed_at < since:
                continue
            payload.append(self._db_game_to_api(db_game))
        return payload

    def sync_local_library(self, force: bool = False) -> None:
        """Sync task to send recent changes to the server and sync back server changes to the local client"""
        global _IS_LOCAL_LIBRARY_SYNCING

        if _IS_LOCAL_LIBRARY_SYNCING:
            return

        if not force and settings.read_setting("last_library_sync_at"):
            since = int(settings.read_setting("last_library_sync_at"))
        else:
            since = None
        request = self._get_request(since)
        if not request:
            return

        LOCAL_LIBRARY_SYNCING.fire()
        any_local_changes = False
        try:
            _IS_LOCAL_LIBRARY_SYNCING = True
            # Once is enough, as the sync no longer creates duplicates
            merge_duplicates = not settings.read_bool_setting(DUPLICATES_MERGED_SETTING, False)
            merge_failed = False
            if merge_duplicates:
                try:
                    any_local_changes = self._merge_duplicate_records()
                except Exception:
                    # Sync anyway. Some games may have been merged already, so still send all games.
                    logger.exception("Failed to merge duplicate library entries")
                    merge_failed = any_local_changes = True
                self.games_categories = get_all_games_categories()
            all_games = get_games()
            local_library = self._db_games_to_api(all_games)
            # After merging, send all games, not just those played since the last sync. Otherwise the
            # server would not know the merged categories, and could make us remove them again.
            local_library_updates = self._db_games_to_api(all_games, since=None if merge_duplicates else since)
            try:
                request.post(data=json.dumps(local_library_updates).encode())
            except http.HTTPError as ex:
                logger.error("Could not send local library to server: %s", ex)
                return None
            if merge_duplicates and not merge_failed:
                # Only now, so that all games are sent again next time if the server was not reachable
                settings.write_setting(DUPLICATES_MERGED_SETTING, True)
            library_keys = set()
            duplicate_keys = set()
            library_map = {}
            library_slugs = set()
            for game in local_library:
                library_key = self._make_game_key(game)
                if library_key in library_keys:
                    duplicate_keys.add(library_key)
                library_keys.add(library_key)
                library_map[library_key] = game
                library_slugs.add(game["slug"])

            for remote_game in request.json:
                remote_key = self._make_game_key(remote_game)
                if remote_key in duplicate_keys:
                    logger.warning("Duplicate game %s, not syncing.", remote_key)
                    continue
                if remote_key in library_map:
                    game = self._get_game(remote_game)
                    if not game:
                        continue
                    changed = False
                    if remote_game["playtime"] > game.playtime:
                        game.playtime = remote_game["playtime"]
                        changed = True
                    if remote_game["lastplayed"] > game.lastplayed:
                        game.lastplayed = remote_game["lastplayed"]
                        changed = True
                    if set(remote_game["categories"]) != set(game.get_categories()):
                        self._update_categories(game, remote_game)
                    if changed:
                        any_local_changes = True
                        game.save()
                else:
                    if remote_game["slug"] in library_slugs:
                        continue
                    self._create_new_game(remote_game)
                    library_slugs.add(remote_game["slug"])
                    any_local_changes = True

            settings.write_setting("last_library_sync_at", int(time.time()))
        finally:
            _IS_LOCAL_LIBRARY_SYNCING = False
            LOCAL_LIBRARY_SYNCED.fire()
            if any_local_changes:
                LOCAL_LIBRARY_UPDATED.fire()

    def delete_from_remote_library(self, games):
        """Task to delete a game entry from the remote library"""
        request = self._get_request()
        if not request:
            return
        try:
            request.delete(data=json.dumps(self._db_games_to_api(games)).encode())
        except http.HTTPError as ex:
            logger.error(ex)
            return None
        return request.json
