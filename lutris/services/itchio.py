"""itch.io service"""

import datetime
import functools
import json
import os
from collections import Counter
from collections.abc import Callable
from gettext import gettext as _
from typing import Any
from urllib.parse import quote_plus, urlencode

from gi.repository import Gtk

from lutris import settings
from lutris.database import games as games_db
from lutris.exceptions import UnavailableGameError
from lutris.gui.dialogs import InputDialog
from lutris.installer import AUTO_ELF_EXE, AUTO_WIN32_EXE
from lutris.installer.installer_file import InstallerFile
from lutris.runners import get_runner_human_name
from lutris.services.base import SERVICE_LOGIN, OnlineService
from lutris.services.service_game import ServiceGame
from lutris.services.service_media import ServiceMedia
from lutris.util import linux
from lutris.util.downloader import SimpleDownloader
from lutris.util.http import HTTPError, Request, UnauthorizedAccessError
from lutris.util.log import logger
from lutris.util.strings import slugify


class ItchIoCoverart(ServiceMedia):
    """itch.io game cover"""

    service = "itchio"
    size = (315, 250)
    dest_path = os.path.join(settings.CACHE_DIR, "itchio/cover")
    file_patterns = ["%s.png"]

    def get_media_url(self, details: dict[str, Any]) -> str | None:
        """Extract cover from API"""
        # Animated (gif) covers have an extra field with a png version of the cover
        if "still_cover_url" in details:
            if details["still_cover_url"]:
                return details["still_cover_url"]
        if "cover_url" in details:
            if details["cover_url"]:
                return details["cover_url"]
        else:
            logger.warning("No field 'cover_url' in API game %s", details)
        return None


class ItchIoCoverartSmall(ItchIoCoverart):
    """itch.io game cover, at 60% size"""

    size = (189, 150)


class ItchIoBanner(ItchIoCoverart):
    """itch.io game cover, at 30% size"""

    size = (95, 75)


class ItchIoGame(ServiceGame):
    """itch.io Game"""

    service = "itchio"

    @classmethod
    def new(cls, igame):
        """Return a Itch.io game instance from the API info"""
        service_game = ItchIoGame()
        service_game.appid = str(igame["id"])
        service_game.slug = slugify(igame["title"])
        service_game.name = igame["title"]
        service_game.details = json.dumps(igame)
        return service_game


class ItchIoService(OnlineService):
    """Service class for itch.io"""

    id = "itchio"
    # According to their branding, "itch.io" is supposed to be all lowercase
    name = _("itch.io")
    icon = "itchio"
    online = True
    drm_free = True
    has_extras = True
    medias = {
        "banner": ItchIoBanner,
        "coverart_small": ItchIoCoverartSmall,
        "coverart_med": ItchIoCoverart,
    }
    default_format = "coverart_med"

    api_url = "https://api.itch.io"
    login_url = "https://itch.io/login"
    redirect_uris = ["https://itch.io/my-feed", "https://itch.io/dashboard"]
    cache_path = os.path.join(settings.CACHE_DIR, "itchio/api/")

    api_key_path = os.path.join(settings.CACHE_DIR, "itchio/api-key")  # must be kept outside of cache-path
    key_cache_file = os.path.join(cache_path, "profile/owned-keys.json")
    collection_list_cache_file = os.path.join(cache_path, "profile/collections.json")
    games_cache_path = os.path.join(cache_path, "games/")
    collection_cache_path = os.path.join(cache_path, "collections/")
    key_cache = {}

    runners_by_trait = {"p_linux": "linux", "p_windows": "wine"}
    platforms_by_runner = {"wine": "Windows", "linux": "Linux"}

    extra_types = (
        "soundtrack",
        "book",
        "video",
        "documentation",
        "mod",
        "audio_assets",
        "graphical_assets",
        "sourcecode",
        "other",
    )

    def login(self, parent=None):
        # The InputDialog doesn't keep any state we need to protect,
        # but we used to so we'll clear this persistent flag.
        self.is_login_in_progress = False

        question = _(
            "Lutris needs an API key to connect to itch.io. You can obtain one\n"
            "from the itch.io <a href='https://itch.io/user/settings/api-keys'>API keys page</a>.\n\n"
            "You should give Lutris its own API key instead of sharing them."
        )

        api_key_dialog = InputDialog(
            {
                "parent": parent,
                "question": question,
                "title": _("Itch.io API key"),
                "initial_value": "",
            }
        )

        result = api_key_dialog.run()
        if result != Gtk.ResponseType.OK:
            api_key_dialog.destroy()
            self.logout()
            return

        # A key copied from a web page can easily pick up a stray space; keys never contain any
        api_key = api_key_dialog.user_value.strip()

        if api_key:
            with open(self.api_key_path, "w") as key_file:
                key_file.write(api_key)
            SERVICE_LOGIN.fire(self)
        else:
            self.logout()

    @property
    def credential_files(self):
        """Return a list of all files used for authentication"""
        return [self.api_key_path]

    def load_api_key(self) -> str | None:
        if not os.path.exists(self.api_key_path):
            return None

        with open(self.api_key_path, "r") as key_file:
            return key_file.read().strip()

    def get_headers(self):
        api_key = self.load_api_key()
        if api_key:
            return {"Authorization": f"Bearer {api_key}"}
        else:
            return {}

    def is_connected(self):
        """Check if service is connected and can call the API"""
        if not self.is_authenticated():
            return False
        try:
            profile = self.fetch_profile()
        except (HTTPError, UnauthorizedAccessError):
            logger.warning("Not connected to itch.io account.")
            return False
        return profile and "user" in profile

    def load(self):
        """Load the user's itch.io library"""
        if not self.is_connected():
            logger.error("User not connected to itch.io")
            return

        # A game can be both owned and in a collection, or in several collections
        games = {}
        for game in self.get_games():
            if game["id"] not in games:
                games[game["id"]] = ItchIoGame.new(game)

        # Titles aren't unique on itch.io. The slug identifies the cover art and the default
        # install directory, so games that would share a slug get their itch.io ID added to it.
        slug_counts = Counter(game.slug for game in games.values())
        for game in games.values():
            if slug_counts[game.slug] > 1:
                game.slug = f"{game.slug}-{game.appid}"
            game.save()
        return list(games.values())

    def make_api_request(self, path, query=None):
        """Make API request"""
        url = "{}/{}".format(self.api_url, path)
        if query is not None and isinstance(query, dict):
            url += "?{}".format(urlencode(query, quote_via=quote_plus))
        try:
            request = Request(
                url,
                headers=self.get_headers(),
            )
            request.get()
            return request.json
        except UnauthorizedAccessError:
            # We aren't logged in, so we'll log out! This allows you to
            # log in again.
            self.logout()
            raise

    def fetch_profile(self):
        """Do API request to get users online profile"""
        return self.make_api_request("profile")

    def fetch_owned_keys(self, query=None):
        """Do API request to get games owned by user (paginated)"""
        return self.make_api_request("profile/owned-keys", query)

    def fetch_collections(self, query=None):
        """Do API request to users collections"""
        return self.make_api_request("profile/collections", query)

    def fetch_collection(self, collection_id):
        """Do API request to get info about a collection"""
        return self.make_api_request(f"collections/{collection_id}")

    def fetch_collection_games(self, collection_id, query=None):
        """Do API request to get the list of games in a collection"""
        return self.make_api_request(f"collections/{collection_id}/collection-games", query)

    def fetch_game(self, game_id):
        """Do API request to get game info"""
        return self.make_api_request(f"games/{game_id}")

    def fetch_uploads(self, game_id, dl_key):
        """Do API request to get downloadables of a game."""
        query = None
        if dl_key is not None:
            query = {"download_key_id": dl_key}
        return self.make_api_request(f"games/{game_id}/uploads", query)

    def fetch_upload(self, upload, dl_key):
        """Do API request to get downloadable of a game"""
        query = None
        if dl_key is not None:
            query = {"download_key_id": dl_key}
        return self.make_api_request(f"uploads/{upload}", query)

    def fetch_build_patches(self, installed, target, dl_key):
        """Do API request to get game patches"""
        query = None
        if dl_key is not None:
            query = {"download_key_id": dl_key}
        return self.make_api_request(f"builds/{installed}/upgrade-paths/{target}", query)

    def get_download_link(self, upload_id, dl_key):
        """Create download link for installation"""
        url = "{}/{}".format(self.api_url, f"uploads/{upload_id}/download")
        if dl_key is not None:
            query = {"download_key_id": dl_key}
            url += "?{}".format(urlencode(query, quote_via=quote_plus))
        return url

    def get_game_cache(self, appid):
        """Create basic cache key based on game slug and appid"""
        return os.path.join(self.games_cache_path, f"{appid}.json")

    def _cache_games(self, games):
        """Store information about owned keys in cache"""
        os.makedirs(self.games_cache_path, exist_ok=True)
        for game in games:
            filename = self.get_game_cache(game["id"])
            key_path = os.path.join(self.games_cache_path, filename)
            with open(key_path, "w", encoding="utf-8") as cache_file:
                json.dump(game, cache_file)

    def _fetch_all_pages(self, fetch_page: Callable[[dict], dict], response_key: str) -> list[dict]:
        """Fetch every page of an itch.io listing until an empty one. itch.io paginates
        by position, not row count, so a short page can still be followed by more"""
        items = []
        query = {"page": 1}
        # Basic security; itch.io will block us long before we get here
        safety = 1000
        while safety:
            response = fetch_page(query)
            if not isinstance(response, dict) or response_key not in response:
                raise ValueError(f"Invalid itch.io response for {response_key}")
            page = response[response_key]
            # The last page comes back as an empty object, not an empty list
            if not isinstance(page, list) and page != {}:
                raise ValueError(f"Invalid itch.io response for {response_key}")
            if not page:
                break
            items += page
            query["page"] += 1
            safety -= 1
        return items

    def get_owned_games(self, force_load=False):
        """Get all owned library keys from itch.io"""
        owned_keys = []
        fresh_data = True

        if (not force_load) and os.path.exists(self.key_cache_file):
            with open(self.key_cache_file, "r", encoding="utf-8") as key_file:
                owned_keys = json.load(key_file)
            fresh_data = False
        else:
            owned_keys += self._fetch_all_pages(self.fetch_owned_keys, "owned_keys")

            os.makedirs(os.path.join(self.cache_path, "profile/"), exist_ok=True)
            with open(self.key_cache_file, "w", encoding="utf-8") as key_file:
                json.dump(owned_keys, key_file)

        games = []
        for key in owned_keys:
            game = key.get("game", {})
            game["download_key_id"] = key["id"]
            games.append(game)

        if fresh_data:
            self._cache_games(games)
        return games

    def get_collection_cache(self, collection_id):
        """Create basic cache key based on collection slug and collection_id"""
        return os.path.join(self.collection_cache_path, f"{collection_id}.json")

    def _cache_collection(self, collection):
        """Store information about collections in cache"""
        os.makedirs(self.collection_cache_path, exist_ok=True)
        filename = self.get_collection_cache(collection["id"])
        key_path = os.path.join(self.collection_cache_path, filename)
        with open(key_path, "w", encoding="utf-8") as cache_file:
            json.dump(collection, cache_file)

    def get_games_in_collections(self, collection_list: list, force_load=False):
        """Get all games from a list of collections"""

        games = []

        known_appids = set()

        # fetch collected games for each collection
        for collection in collection_list:
            fresh_data = True

            collection_cache_path = self.get_collection_cache(collection["id"])

            if (not force_load) and os.path.exists(collection_cache_path):
                with open(collection_cache_path, "r", encoding="utf-8") as key_file:
                    collection = json.load(key_file)
                fresh_data = False
            else:
                # get the list of games in that collection
                collection["games"] = self._fetch_all_pages(
                    functools.partial(self.fetch_collection_games, collection["id"]), "collection_games"
                )

                # filter out bad data for safety
                collection["games"] = [
                    col_game for col_game in collection["games"] if "game" in col_game and "id" in col_game["game"]
                ]

                # try to get download keys from cache
                for col_game in collection["games"]:
                    game = col_game["game"]
                    game_cache_path = self.get_game_cache(game["id"])
                    if (
                        "can_be_bought" in game.get("traits", [])
                        and game.get("min_price", 0) > 0
                        and os.path.exists(game_cache_path)
                    ):
                        with open(game_cache_path, "r", encoding="utf-8") as key_file:
                            cached_game = json.load(key_file)
                            if "download_key_id" in cached_game:
                                game["download_key_id"] = cached_game["download_key_id"]

                # cache the resulting collection
                self._cache_collection(collection)

            if fresh_data:
                self._cache_games([col_game["game"] for col_game in collection["games"]])

            for col_game in collection["games"]:
                game = col_game["game"]
                if game["id"] not in known_appids:
                    known_appids.add(game["id"])
                    games.append(game)
        return games

    def get_collection_list(self, force_load=False):
        collections = []
        if (not force_load) and os.path.exists(self.collection_list_cache_file):
            with open(self.collection_list_cache_file, "r", encoding="utf-8") as key_file:
                collections = json.load(key_file)
        else:
            collections = self.fetch_collections().get("collections", [])
            with open(self.collection_list_cache_file, "w", encoding="utf-8") as key_file:
                json.dump(collections, key_file)
        return collections

    def get_games(self):
        """Return games from the user's library"""
        # get and cache owned games; this populates collections.json for later
        owned_games = self.get_owned_games()

        # get all collections
        collections = self.get_collection_list()

        # if there are collections titled "lutris" (case insestitive) we use only these
        lutris_collections = [col for col in collections if col.get("title", "").casefold() == "lutris" and "id" in col]

        if len(lutris_collections) > 0:
            games = self.get_games_in_collections(lutris_collections)
        else:
            # otherwise, dig up every game we can find!
            games = owned_games + self.get_games_in_collections(collections)

        filtered_games = []
        for game in games:
            classification = game.get("classification")
            if not classification or classification == "game":
                if self._get_detail_runners(game):
                    filtered_games.append(game)
        return filtered_games

    def get_key(self, appid):
        """Retrieve cache information on a key"""
        if not appid:
            raise ValueError("Missing Itch.io app ID")
        game_filename = self.get_game_cache(appid)
        game = {}

        if os.path.exists(game_filename):
            with open(game_filename, "r", encoding="utf-8") as game_file:
                game = json.load(game_file)
        else:
            try:
                game = self.fetch_game(appid).get("game", {})
                self._cache_games([game])
            except HTTPError:
                return

        traits = game.get("traits", [])
        if "can_be_bought" not in traits:
            # If game can not be bought it can not have a key
            return
        if "download_key_id" in game:
            # Return cached key
            return game["download_key_id"]
        if not game.get("min_price", 0):
            # We have no key but the game can be played for free
            return

        # Reload whole key library to check if a key was added
        library = self.get_owned_games(True)
        # The API gives IDs as numbers, but Lutris stores them as strings
        game = next((x for x in library if str(x["id"]) == str(appid)), game)

        if "download_key_id" in game:
            return game["download_key_id"]
        return

    def get_extras(self, appid):
        """Return a list of bonus content for itch.io game."""
        key = self.get_key(appid)
        try:
            uploads = self.fetch_uploads(appid, key)
        except HTTPError:
            return []
        all_extras = {}
        extras = []
        for upload in uploads["uploads"]:
            if upload["type"] not in self.extra_types:
                continue
            extras.append(
                {
                    "name": upload.get("filename", "").strip().capitalize(),
                    "type": upload.get("type", "").strip(),
                    "total_size": upload.get("size", 0),
                    "id": str(upload["id"]),
                }
            )
        if extras:
            all_extras["Bonus Content"] = extras
        return all_extras

    @staticmethod
    def _get_detail_runners(details: dict[str, Any], fix_missing_platforms: bool = True) -> list[str]:
        """Extracts the runners available for a given game, given its details.
        This test the traits for specific platforms, and returns the runners
        in a priority order- Linux is first, which occasionally matters.

        Normally, if a game has no platforms we'll assume a default set of runners,
        but 'fix_missing_platforms' may be set to false to turn this off."""
        runners = []
        traits = details.get("traits", [])
        for trait, runner in ItchIoService.runners_by_trait.items():
            if trait in traits:
                runners.append(runner)

        # Special case- some games don't list platform at all. If the game has
        # no "p_" traits- not even "p_osx"- we can assume *all* our platforms are
        # supported and hope for the best!

        if fix_missing_platforms and not runners:
            if not any(t for t in traits if t.startswith("p_")):
                logger.warning(
                    "The itch.io game '%s' has no platforms lists; Lutris will assume all supported runners will work.",
                    details.get("title"),
                )
                return list(ItchIoService.runners_by_trait.values())

        return runners

    def get_installed_slug(self, db_game):
        return db_game["slug"]

    def generate_installer(self, db_game: dict[str, Any]) -> dict[str, Any]:
        """Auto generate installer for itch.io game"""
        details = json.loads(db_game["details"])
        runners = self._get_detail_runners(details)

        if runners:
            return self._generate_installer(runners[0], db_game)

        logger.warning("No supported platforms found")
        return {}

    def generate_installers(self, db_game: dict[str, Any]) -> list[dict]:
        """Auto generate installer for itch.io game"""
        details = json.loads(db_game["details"])

        runners = self._get_detail_runners(details)
        installers = [self._generate_installer(runner, db_game) for runner in runners]

        if len(installers) > 1:
            for installer in installers:
                runner_human_name = get_runner_human_name(installer["runner"])
                installer["version"] += " " + (runner_human_name or installer["runner"])

        return installers

    def _generate_installer(self, runner, db_game: dict[str, Any]) -> dict[str, Any]:
        if runner == "linux":
            game_config = {"exe": AUTO_ELF_EXE}
            script = [
                {"extract": {"file": "itchupload", "dst": "$CACHE"}},
                {"merge": {"src": "$CACHE", "dst": "$GAMEDIR"}},
            ]
        elif runner == "wine":
            game_config = {"exe": AUTO_WIN32_EXE}
            script = [{"task": {"name": "create_prefix"}}, {"install_or_extract": "itchupload"}]
        else:
            logger.warning(f"'{runner}' is not a supported runner for itchio")
            return {}

        return {
            "name": db_game["name"],
            "version": "itch.io",
            "slug": db_game["slug"],
            "game_slug": self.get_installed_slug(db_game),
            "runner": runner,
            "itchid": db_game["appid"],
            "script": {
                "files": [{"itchupload": "N/A:Select the installer from itch.io"}],
                "game": game_config,
                "installer": script,
            },
        }

    def get_installed_runner_name(self, db_game: dict[str, Any]) -> str:
        details = json.loads(db_game["details"])
        runners = self._get_detail_runners(details)
        return runners[0] if runners else ""

    def get_game_platforms(self, db_game: dict) -> list[str]:
        details = json.loads(db_game["details"])

        runners = self._get_detail_runners(details, fix_missing_platforms=False)
        return [self.platforms_by_runner[r] for r in runners]

    def _check_update_with_db(self, db_game, key, upload=None):
        stamp = 0
        if upload:
            uploads = [upload["upload"] if "upload" in upload else upload]
        else:
            uploads = self.fetch_uploads(db_game["service_id"], key)
            if "uploads" in uploads:
                uploads = uploads["uploads"]

        for _upload in uploads:
            # skip extras
            if _upload["type"] in self.extra_types:
                continue
            ts = self._rfc3999_to_timestamp(_upload["updated_at"])
            if (not stamp) or (ts > stamp):
                stamp = ts

        if stamp:
            dbg = games_db.get_games_where(
                installed_at__lessthan=stamp, service=self.id, service_id=db_game["service_id"]
            )
            return len(dbg)
        return False

    def get_update_installers(self, db_game):
        """Check for updates"""
        patch_installers = []
        key = self.get_key(db_game["service_id"])
        upload = None
        outdated = False
        patch_url = None
        info = {}
        info_filename = os.path.join(db_game["directory"], ".lutrisgame.json")
        if os.path.exists(info_filename):
            with open(info_filename, encoding="utf-8") as info_file:
                info = json.load(info_file)
            if "upload" in info:
                # TODO: Implement wharf patching
                # if "build" in info and info["build"]:
                #     upload = self.fetch_upload(info["upload"], key)
                #     patches = self.fetch_build_patches(info["build"], upload["build_id"], key)
                #     patch_urls = []
                #     for build in patches["upgrade_path"]["builds"]:
                #         patch_urls.append("builds/{}/download/patch/default".format(build["id"]))
                # else:
                # Do overinstall of upload / Full build url
                try:
                    upload = self.fetch_upload(info["upload"], key)
                    upload = upload["upload"] if "upload" in upload else upload
                    patch_url = self.get_download_link(info["upload"], key)
                except HTTPError as error:
                    if error.code == 400:
                        # Bad request probably means the upload was removed
                        logger.info("Upload %s for %s seems to be removed.", info["upload"], db_game["name"])
                        outdated = True

                if upload:
                    ts = self._rfc3999_to_timestamp(upload.get("updated_at", 0))
                    if int(info.get("date", 0)) >= ts:
                        return
                    info["date"] = int(datetime.datetime.now().timestamp())

        # Skip time based checks if we already know it's outdated
        if not outdated:
            outdated = self._check_update_with_db(db_game, key, upload)

        if outdated:
            installer = {
                "version": "itch.io",
                "name": db_game["name"],
                "slug": db_game["installer_slug"],
                "game_slug": self.get_installed_slug(db_game),
                "runner": db_game["runner"],
                "script": {
                    "extends": db_game["installer_slug"],
                    "files": [],
                    "installer": [
                        {"extract": {"file": "itchupload", "dst": "$CACHE"}},
                    ],
                },
            }

            if patch_url:
                installer["script"]["files"] = [
                    {
                        "itchupload": {
                            "url": patch_url,
                            "filename": "update.zip",
                            "downloader": lambda f, url=patch_url: SimpleDownloader(
                                url, f.download_file, overwrite=True, headers=self.get_headers()
                            ),
                        }
                    }
                ]
            else:
                installer["script"]["files"] = [{"itchupload": "N/A:Select the installer from itch.io"}]

            if db_game["runner"] == "linux":
                installer["script"]["installer"].append(
                    {"merge": {"src": "$CACHE", "dst": "$GAMEDIR"}},
                )
            elif db_game["runner"] == "wine":
                installer["script"]["installer"].append(
                    {"merge": {"src": "$CACHE", "dst": "$GAMEDIR/drive_c/%s" % db_game["slug"]}}
                )

            if patch_url:
                installer["script"]["installer"].append(
                    {"write_json": {"data": info, "file": info_filename, "merge": True}}
                )

            patch_installers.append(installer)
        return patch_installers

    def get_dlc_installers_runner(self, db_game, runner, only_owned=True):
        """itch.io does currently not officially support dlc"""
        return []

    def get_installer_files(self, installer, installer_file_id):
        """Replace the user provided file with download links from itch.io"""

        key = self.get_key(installer.service_appid)
        try:
            uploads = self.fetch_uploads(installer.service_appid, key)
        except HTTPError as ex:
            raise UnavailableGameError(_("Couldn't load the downloads for this game")) from ex
        filtered = []
        files = []
        link = None
        filename = "setup.zip"

        file = next(_file.copy() for _file in installer.script_files if _file.id == installer_file_id)
        if not file.url.startswith("N/A"):
            link = file.url

        data = {
            "service": self.id,
            "appid": installer.service_appid,
            "slug": installer.game_slug,
            "runner": installer.runner,
            "date": int(datetime.datetime.now().timestamp()),
        }

        if not link:
            for upload in uploads["uploads"]:
                # default =  games/tools ("executables")
                if upload["type"] == "default" and (installer.runner in ("linux", "wine")):
                    upload_runners = self._get_detail_runners(upload, fix_missing_platforms=False)
                    if installer.runner not in upload_runners:
                        continue

                    is_demo = "demo" in upload["traits"]
                    upload["Weight"] = self.get_file_weight(upload["filename"], is_demo)
                    if upload["Weight"] == 0xFF:
                        continue

                    filtered.append(upload)
                    continue
                # TODO: Implement embedded types: flash, unity, java, html
                # I have not found keys for embdedded games
                # but people COULD write custom installers.
                # So far embedded games can be played directly on itch.io

        if len(filtered) > 0 and not link:
            filtered.sort(key=lambda upload: upload["Weight"])
            # Lutris does not support installer selection
            upload = filtered[0]
            data["upload"] = str(upload["id"])
            if "build_id" in upload:
                data["build"] = str(upload["build_id"])

            link = self.get_download_link(upload["id"], key)
            filename = upload["filename"]

        if link:
            # Adding a file with some basic info for e.g. patching
            installer.script["installer"].append(
                {"write_json": {"data": data, "file": "$GAMEDIR/.lutrisgame.json", "merge": False}}
            )

            files.append(
                InstallerFile(
                    installer.game_slug,
                    installer_file_id,
                    {
                        "url": link,
                        "filename": filename or file.filename or "setup.zip",
                        "downloader": lambda f, url=link: SimpleDownloader(
                            url, f.download_file, overwrite=True, headers=self.get_headers()
                        ),
                    },
                )
            )

        return files

    def get_extras_files(self, installer, selected_extras):
        """Download selected extras from itch.io"""
        key = self.get_key(installer.service_appid)
        try:
            uploads = self.fetch_uploads(installer.service_appid, key)
        except HTTPError as ex:
            raise UnavailableGameError(_("Couldn't load the downloads for this game")) from ex

        selected_extras_ids = set(str(x["id"]) for x in selected_extras)
        extra_files = []

        for upload in uploads["uploads"]:
            if upload["type"] not in self.extra_types:
                continue
            if str(upload["id"]) not in selected_extras_ids:
                continue
            link = self.get_download_link(upload["id"], key)
            extra_files.append(
                InstallerFile(
                    installer.game_slug,
                    str(upload["id"]),
                    {
                        "url": link,
                        "filename": upload["filename"],
                        "downloader": lambda f, url=link: SimpleDownloader(
                            url, f.download_file, overwrite=True, headers=self.get_headers()
                        ),
                    },
                )
            )

        return extra_files

    def get_patch_files(self, installer, installer_file_id):
        """Similar to get_installer_files but for patches"""
        return self.get_installer_files(installer, installer_file_id)

    def get_file_weight(self, name, demo):
        name_folded = name.casefold()
        if name_folded.endswith(".rpm"):
            return 0xFF  # Not supported as an extractor
        # Exclude non-game files that are sometimes miscategorized as "default"
        if any(pattern in name_folded for pattern in ("wallpaper", "background", "artwork", "poster")):
            return 0xFF
        weight = 0x0
        # Deprioritize .deb packages
        if name_folded.endswith(".deb"):
            weight |= 0x01
        # Deprioritize 'wrong bitness' installers
        if linux.LINUX_SYSTEM.is_64_bit:
            if "386" in name_folded or "32" in name_folded:
                weight |= 0x08
        else:
            if "64" in name_folded:
                weight |= 0x10
        # Deprioritize builds for incompatible CPU architecture
        arch = linux.LINUX_SYSTEM.arch
        is_arm_build = any(a in name_folded for a in ("arm64", "aarch64", "armhf", "armv7"))
        is_x86_build = any(a in name_folded for a in ("x86_64", "amd64", "x86-64"))
        if arch in ("x86_64", "i386") and is_arm_build:
            weight |= 0x20
        elif arch in ("aarch64", "armv7") and is_x86_build:
            weight |= 0x20
        # Deprioritize demos- these are not even the game.
        if demo:
            weight |= 0x40
        return weight

    def get_store_url(self, db_game: dict) -> str:
        details = db_game.get("details")
        if details:
            url = json.loads(details).get("url")
            if url:
                return url
        return ""

    def get_game_release_date(self, db_game: dict):
        details = db_game.get("details")
        if details:
            details = json.loads(details)
            # Game Release
            release_date = details.get("created_at")
            if release_date is None:
                # Last Update Release
                release_date = details.get("published_at")
            if release_date is not None and isinstance(release_date, str):
                # Return as YYYY-MM-DD
                return release_date[:10]
        return ""

    def _rfc3999_to_timestamp(self, _s):
        # Python does ootb not fully comply with RFC3999; Cut after seconds
        return datetime.datetime.fromisoformat(_s[: _s.rfind(".")]).timestamp()
