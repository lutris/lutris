"""Module for handling the GOG service"""

import json
import os
import time
import typing
from collections import defaultdict
from gettext import gettext as _
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlparse

from lxml import etree

from lutris import settings
from lutris.exceptions import AuthenticationError, UnavailableGameError
from lutris.installer import AUTO_ELF_EXE, AUTO_WIN32_EXE
from lutris.installer.installer_file import InstallerFile
from lutris.installer.installer_file_collection import InstallerFileCollection
from lutris.runners import get_runner_human_name
from lutris.services.base import SERVICE_LOGIN, AuthTokenExpiredError, OnlineService
from lutris.services.service_game import ServiceGame
from lutris.services.service_media import ServiceMedia
from lutris.util import i18n, system
from lutris.util.gog import uses_gog_scummvm
from lutris.util.gog_downloader import GOGDownloader
from lutris.util.http import HTTPError, Request, UnauthorizedAccessError
from lutris.util.log import logger
from lutris.util.strings import human_size, slugify

if typing.TYPE_CHECKING:
    from lutris.installer.installer import LutrisInstaller

### GOG Api limits requests to 50 comma-separated ids: https://gogapidocs.readthedocs.io/en/latest/galaxy.html#get--products
MAX_PRODUCT_IDS_PER_REQUEST = 50

# GOG's own codes for the language of some installers and patches, where they differ from the locale's
GOG_INSTALLER_LANGUAGES = {
    "bg": "bl",
    "cs": "cz",
    "ja": "jp",
    "nb": "no",
    "pt_BR": "br",
    "zh_CN": "cn",
    "zh_SG": "cn",
}


class GogSmallBanner(ServiceMedia):
    """Small size game logo"""

    service = "gog"
    size = (100, 60)
    dest_path = os.path.join(settings.CACHE_DIR, "gog/banners/small")
    file_patterns = ["%s.jpg"]
    api_field = "image"
    url_pattern = "https:%s_prof_game_100x60.jpg"


class GogMediumBanner(GogSmallBanner):
    """Medium size game logo"""

    size = (196, 110)
    dest_path = os.path.join(settings.CACHE_DIR, "gog/banners/medium")
    url_pattern = "https:%s_196.jpg"


class GogLargeBanner(GogSmallBanner):
    """Big size game logo"""

    size = (392, 220)
    dest_path = os.path.join(settings.CACHE_DIR, "gog/banners/large")
    url_pattern = "https:%s_392.jpg"


class GOGGame(ServiceGame):
    """Representation of a GOG game"""

    service = "gog"

    @classmethod
    def new_from_gog_game(cls, gog_game):
        """Return a GOG game instance from the API info"""
        service_game = GOGGame()
        service_game.appid = str(gog_game["id"])
        service_game.slug = gog_game["slug"]
        service_game.name = gog_game["title"]
        service_game.details = json.dumps(gog_game)
        return service_game


class GOGService(OnlineService):
    """Service class for GOG"""

    id = "gog"
    name = _("GOG")
    icon = "gog"
    has_extras = True
    drm_free = True
    medias = {"banner_small": GogSmallBanner, "banner": GogMediumBanner, "banner_large": GogLargeBanner}
    default_format = "banner"

    embed_url = "https://embed.gog.com"
    api_url = "https://api.gog.com"

    client_id = "46899977096215655"
    client_secret = "9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9"
    redirect_uris = ["https://embed.gog.com/on_login_success?origin=client"]

    login_success_url = "https://www.gog.com/on_login_success"
    cookies_path = os.path.join(settings.CACHE_DIR, ".gog.auth")
    token_path = os.path.join(settings.CACHE_DIR, ".gog.token")
    cache_path = os.path.join(settings.CACHE_DIR, "gog-library.json")

    runner_to_os_dict = {"wine": "windows", "linux": "linux"}

    def __init__(self):
        super().__init__()

        gog_locales = {
            "en": "en-US",
            "de": "de-DE",
            "fr": "fr-FR",
            "pl": "pl-PL",
            "ru": "ru-RU",
            "zh": "zh-Hans",
        }
        self.locale = gog_locales.get(i18n.get_lang(), "en-US")

    @property
    def login_url(self):
        """Return authentication URL"""
        params = {
            "client_id": self.client_id,
            "layout": "client2",
            "redirect_uri": self.redirect_uris[0],
            "response_type": "code",
        }
        return "https://auth.gog.com/auth?" + urlencode(params)

    @property
    def credential_files(self) -> list[str]:
        return [self.cookies_path, self.token_path]

    def is_connected(self) -> bool:
        """Return whether the user is authenticated and if the service is available"""
        if not self.is_authenticated():
            return False
        try:
            user_data = self.get_user_data()
        except AuthenticationError:
            return False
        except UnauthorizedAccessError:
            logger.warning("GOG token is invalid")
            return False
        except HTTPError as ex:
            logger.exception("Failed to query user data: %s", ex)
            return False
        return bool(user_data and "username" in user_data)

    def load(self) -> list[GOGGame]:
        """Load the user game library from the GOG API"""
        if not self.is_connected():
            logger.error("User not connected to GOG")
            return []
        try:
            games = [GOGGame.new_from_gog_game(game) for game in self.get_library()]
        except AuthenticationError as ex:
            logger.warning("GOG session expired during library load")
            raise AuthTokenExpiredError("GOG token expired, please log in again") from ex
        for game in games:
            game.save()
        self.match_games()
        return games

    def login_callback(self, url) -> None:
        return self.request_token(url)

    def request_token(self, url: str = "", refresh_token: str = "") -> None:
        """Get authentication token from GOG"""
        if refresh_token:
            grant_type = "refresh_token"
            extra_params = {"refresh_token": refresh_token}
        else:
            grant_type = "authorization_code"
            parsed_url = urlparse(url)
            response_params = dict(parse_qsl(parsed_url.query))
            if "code" not in response_params:
                logger.error("code not received from GOG")
                logger.error(response_params)
                return
            extra_params = {
                "code": response_params["code"],
                "redirect_uri": self.redirect_uris[0],
            }

        params = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "grant_type": grant_type,
        }
        params.update(extra_params)
        url = "https://auth.gog.com/token?" + urlencode(params)
        request = Request(url, redacted_query_parameters=("refresh_token", "code"))
        try:
            request.get()
        except HTTPError as http_error:
            # Only a rejection from GOG means the credentials are bad; if we could not
            # reach GOG at all (no code) or it is failing (5xx), the token may still be fine.
            if not http_error.code or http_error.code >= 500:
                raise
            logger.exception("Failed to get GOG token; clearing existing credentials")
            self.logout()
            return

        token = request.json
        with open(self.token_path, "w", encoding="utf-8") as token_file:
            token_file.write(json.dumps(token))
        if not refresh_token:
            SERVICE_LOGIN.fire(self)

    def load_token(self) -> dict:
        """Load token from disk"""
        if not os.path.exists(self.token_path):
            raise AuthenticationError("No GOG token available")

        with open(self.token_path, encoding="utf-8") as token_file:
            token_content = json.loads(token_file.read())

        if not token_content:
            raise AuthenticationError("No GOG token available")

        return token_content

    def get_token_age(self) -> float:
        """Return age of token"""
        token_stat = os.stat(self.token_path)
        token_modified = token_stat.st_mtime
        return time.time() - token_modified

    def make_request(self, url: str) -> Any:
        """Send a cookie authenticated HTTP request to GOG"""
        request = Request(url, cookies=self.load_cookies())
        request.get()
        if request.content.startswith(b"<"):
            raise AuthenticationError("Token expired, please log in again")
        return request.json

    def make_api_request(self, url: str) -> Any:
        """Send a token authenticated request to GOG"""
        token = self.load_token()

        if self.get_token_age() > 2600:
            self.request_token(refresh_token=token["refresh_token"])
            token = self.load_token()
        headers = {"Authorization": "Bearer " + token["access_token"]}
        request = Request(url, headers=headers, cookies=self.load_cookies())
        request.get()
        return request.json

    def get_user_data(self) -> dict:
        """Return GOG profile information"""
        url = "https://embed.gog.com/userData.json"
        return self.make_api_request(url)

    def get_library(self) -> list[dict]:
        """Return the user's library of GOG games"""
        if system.path_exists(self.cache_path):
            logger.debug("Returning cached GOG library")
            with open(self.cache_path, "r", encoding="utf-8") as gog_cache:
                return json.load(gog_cache)

        total_pages = 1
        games = []
        page = 1
        while page <= total_pages:
            products_response = self.get_products_page(page=page)
            page += 1
            total_pages = products_response["totalPages"]
            games += products_response["products"]
        with open(self.cache_path, "w", encoding="utf-8") as gog_cache:
            json.dump(games, gog_cache)
        return games

    def get_service_game(self, gog_game: dict) -> GOGGame:
        return GOGGame.new_from_gog_game(gog_game)

    def get_products_page(self, page: int = 1, search: str | None = None) -> Any:
        """Return a single page of games"""
        if not self.is_authenticated():
            raise AuthenticationError("User is not logged in")
        params = {"mediaType": "1"}
        if page:
            params["page"] = page
        if search:
            params["search"] = search
        url = self.embed_url + "/account/getFilteredProducts?" + urlencode(params)
        result = self.make_request(url)
        # HACK:
        # All of this works around the fact that the worksOn tag in the product
        # JSON is currently broken, where a game apparently "worksOn" nothing. So
        # we fall back to GOG's API for the games on sales.
        #
        # Retrieving this info may fail for games that are in your inventory,
        # but no longer available from the store. In that case we fake it.
        for product in result["products"]:
            worksOn = product["worksOn"]
            if worksOn.get("Windows") or worksOn.get("Linux") or worksOn.get("Mac"):
                continue  # If the game works on any platform, that'll do.

            try:
                info = self.get_store_details(str(product["id"]))
                supported_os = info["_embedded"]["supportedOperatingSystems"]
            except Exception as ex:
                logger.exception(
                    "Unable to retreive corrected OS support from GOG, falling back to 'Windows only': %s", ex
                )
                supported_os = [{"operatingSystem": {"name": "windows"}}]

            for cur_os in supported_os:
                os_name = cur_os["operatingSystem"].get("name")
                match os_name:
                    case "windows":
                        worksOn["Windows"] = True
                    case "linux":
                        worksOn["Linux"] = True
                    case "osx":
                        worksOn["Mac"] = True
        # end hack
        return result

    def get_store_details(self, product_id: str) -> Any:
        """Return what GOG's store says about a game, which the library leaves out."""
        return self.make_request("%s/v2/games/%s" % (self.api_url, product_id))

    def uses_dosbox(self, product_id: str) -> bool:
        """True if GOG runs a game in DOSBox, as its store says; False too if that can't
        be found out. This covers the games that ship their own copy of DOSBox as well
        as those with DOSBox as a dependency of their build."""
        try:
            return bool(self.get_store_details(product_id).get("isUsingDosBox"))
        except (HTTPError, ValueError, AttributeError, AuthenticationError):
            logger.exception("Unable to find out whether GOG game %s uses DOSBox", product_id)
            return False

    def get_game_dlcs(self, product_id: str) -> list[dict]:
        """Return the list of DLC products for a game"""
        game_details = self.get_game_details(product_id)
        unified_json = []
        if not game_details.get("dlcs") or game_details.get("dlcs") == []:
            return []
        # If ids greater than 50 split request
        dlc_products = game_details["dlcs"].get("products")
        if not dlc_products:
            return []
        if len(dlc_products) > MAX_PRODUCT_IDS_PER_REQUEST:
            # Get product ids only form json
            product_ids = []
            for product in game_details["dlcs"]["products"]:
                product_ids.append(product.get("id"))
            # Get number of requests by batches of 50
            for start_index in range(0, len(product_ids), MAX_PRODUCT_IDS_PER_REQUEST):
                # Get last index of product list to query
                end_index = start_index + MAX_PRODUCT_IDS_PER_REQUEST
                if end_index > len(product_ids):
                    end_index = len(product_ids)
                # Build string of product ids
                product_ids_subset = product_ids[start_index:end_index]
                product_ids_string = ",".join(str(pid) for pid in product_ids_subset)
                print("{} through {}".format(product_ids_subset[0], product_ids_subset[-1]))
                # Send batched request
                request_json = self.make_api_request(
                    "{}/products/?ids={}&expand=downloads".format(self.api_url, product_ids_string)
                )
                # Append products from response to unified JSON
                for product in request_json:
                    unified_json.append(product)
        else:
            # Default logic
            all_products_url = game_details["dlcs"]["expanded_all_products_url"]
            unified_json = self.make_api_request(all_products_url)

        # Return unified JSON object
        return unified_json

    def get_game_details(self, product_id: str) -> dict:
        """Return game information for a given game"""
        if not product_id:
            raise ValueError("Missing product ID")
        logger.info("Getting game details for %s", product_id)
        url = "{}/products/{}?expand=downloads&locale={}".format(self.api_url, product_id, self.locale)
        return self.make_api_request(url)

    def get_download_info(self, downlink: str) -> list[dict]:
        """Return file download information, a list of dict containing the 'url' and
        'filename' for each file."""
        logger.info("Getting download info for %s", downlink)
        try:
            response = self.make_api_request(downlink)
        except HTTPError as ex:
            logger.error("HTTP error: %s", ex)
            return []
        if not response:
            logger.error("No download info obtained for %s", downlink)
            return []

        expanded = []
        for field in ("checksum", "downlink"):
            field_url = response[field]
            parsed = urlparse(field_url)
            query = dict(parse_qsl(parsed.query))
            exp = {"url": response[field]}

            if "path" in query:
                exp["filename"] = os.path.basename(query["path"])
            else:
                quoted_name = os.path.basename(parsed.path)
                filename = unquote(quoted_name)
                exp["filename"] = filename
                # Prior releases of Lutris did not unquote the name, so we'll provide the unquoted
                # name as an alternate so we can use download files that have that name, and
                # not re-download them.
                exp["alternate_filenames"] = [quoted_name] if quoted_name != filename else []

            expanded.append(exp)
        return expanded

    def get_downloads(self, gogid: str) -> dict:
        """Return all available downloads for a GOG ID"""
        if not gogid:
            logger.warning("Unable to get GOG data because no GOG ID is available")
            return {}
        gog_data = self.get_game_details(gogid)
        if not gog_data:
            logger.warning("Unable to get GOG data for game %s", gogid)
            return {}
        return gog_data["downloads"]

    def get_extras(self, gogid: str) -> dict[str, list[dict]]:
        """Return a list of bonus content available for a GOG ID and its DLCs"""
        logger.debug("Download extras for GOG ID %s and its DLCs", gogid)
        game = self.get_game_details(gogid)
        if not game:
            logger.warning("Unable to get GOG data for game %s", gogid)
            return {}

        try:
            dlcs = self.get_game_dlcs(gogid)
        except Exception as ex:
            # I would rather just propagate this, but I'm fixing code from
            # commit f7842ec6 which says "don't crash when user isn't logged
            # in to GOG" so I guess we'll try to provide what extras we can,
            # without DLCs.
            logger.exception("Unable to retrieve DLC: %s", ex)
            dlcs = {}

        products = [game, *dlcs] if dlcs else [game]
        all_extras = {}
        for product in products:
            # Extras for DLCs you don't own are listed, but are not installable.
            if product.get("is_installable"):
                extras = [
                    {
                        "name": download.get("name", "").strip().capitalize(),
                        "type": download.get("type", "").strip(),
                        "total_size": download.get("total_size", 0),
                        "id": str(download["id"]),
                        "downlinks": [f["downlink"] for f in download.get("files") or [] if f.get("downlink")],
                    }
                    for download in product["downloads"].get("bonus_content") or []
                ]
                if extras:
                    all_extras[product.get("title", "").strip()] = extras
        return all_extras

    def get_installers(
        self, downloads: dict[str, list[dict]], runner_name: str | None, language: str = "en"
    ) -> list[dict]:
        """Return available installers for a GOG game"""
        # Mac installers are never usable; Linux ones are preferred over Windows ones.
        all_installers = sorted(
            [installer for installer in downloads.get("installers", []) if installer["os"] in ("linux", "windows")],
            key=lambda i: i["os"] != "linux",
        )
        selected_installers = []
        if runner_name:
            preferred_os = self.runner_to_os_dict[self._normalize_runner_name(runner_name)]
            selected_installers = [installer for installer in all_installers if installer["os"] == preferred_os]
        if not selected_installers:
            # Fall back to the installers for the other OS; scripts may deliberately want
            # those (data extraction, engine reimplementations), and plenty of games have
            # no native Linux build to offer a Linux runner.
            selected_installers = all_installers
        selected_language = self.determine_language_installer(selected_installers, language)
        return [installer for installer in selected_installers if installer["language"] == selected_language]

    def _normalize_runner_name(self, runner: str) -> str:
        """Normalize a runner name to either 'linux' or 'wine'."""
        return "linux" if runner == "linux" else "wine"

    def get_update_versions(self, gog_id: str, runner_name: str | None) -> dict[str, list]:
        """Return updates available for a game, keyed by patch name. GOG lists each part of a
        multi-part patch separately, under the same name; their versions are not unique, and
        may be blank."""

        filter_os = self.runner_to_os_dict[self._normalize_runner_name(runner_name)] if runner_name else None

        games_detail = self.get_game_details(gog_id)
        patches = (games_detail or {}).get("downloads", {}).get("patches")
        if not patches:
            logger.info("No patches for %s", gog_id)
            return {}
        patch_versions = defaultdict(list)
        for patch in patches:
            if filter_os:
                patch_os = patch.get("os")
                if patch_os and filter_os != patch_os.casefold():
                    continue
            patch_versions[patch["name"]].append(patch)

        # Some patches are offered in several languages; we want just one of them.
        for name, parts in patch_versions.items():
            language = self.determine_language_installer(parts)
            patch_versions[name] = [part for part in parts if part.get("language") == language] or parts
        return patch_versions

    def determine_language_installer(self, gog_installers: list[dict], default_language: str = "en") -> str:
        """Return locale language string if available in gog_installers"""
        user_locale = i18n.get_user_locale() or ""
        language = user_locale[:2]
        gog_language = GOG_INSTALLER_LANGUAGES.get(user_locale) or GOG_INSTALLER_LANGUAGES.get(language, language)
        for candidate in (gog_language, language):
            if any(installer["language"] == candidate for installer in gog_installers):
                return candidate
        return default_language

    def query_download_links(self, download: dict[str, list[dict]]) -> list[dict]:
        """Convert files from the GOG API to a format compatible with lutris installers"""
        download_links = []
        for game_file in download.get("files", []):
            downlink = game_file.get("downlink")
            if not downlink:
                logger.error("No download information for %s", game_file)
                continue
            for info in self.get_download_info(downlink):
                download_links.append(
                    {
                        "name": download.get("name", ""),
                        "os": download.get("os", ""),
                        "type": download.get("type", ""),
                        "total_size": download.get("total_size", 0),
                        "id": str(game_file["id"]),
                        "url": info["url"],
                        "filename": info["filename"],
                        "alternate_filenames": info["alternate_filenames"],
                    }
                )
        return download_links

    def get_extras_files(self, installer: "LutrisInstaller", selected_extras: list[dict]) -> list[InstallerFile]:
        extra_files = []
        for extra in selected_extras:
            downlinks = extra.get("downlinks") or []
            links = [info for link in downlinks for info in self.get_download_info(link)]

            if not links:
                logger.error("No download link for bonus content '%s' could be obtained.", extra.get("name"))

            for link in links:
                if link["filename"].endswith(".xml"):
                    # GOG gives a link for checksum XML files for bonus content
                    # but downloading them results in a 404 error.
                    continue
                extra_files.append(
                    InstallerFile(
                        installer.game_slug,
                        str(extra["id"]),
                        {
                            "url": link["url"],
                            "filename": link["filename"],
                            "alternate_filenames": link["alternate_filenames"],
                        },
                    )
                )
        return extra_files

    def _get_installer_links(self, installer: "LutrisInstaller", downloads: dict) -> list[dict]:
        """Return links to downloadable files from a list of downloads"""
        try:
            gog_installers = self.get_installers(downloads, installer.runner)
            if not gog_installers:
                return []
            if len(gog_installers) > 1:
                logger.warning("More than 1 GOG installer found, picking first.")
            _installer = gog_installers[0]
            return self.query_download_links(_installer)
        except HTTPError as err:
            raise UnavailableGameError(_("Couldn't load the download links for this game")) from err

    def get_patch_files(self, installer: "LutrisInstaller", installer_file_id: str) -> list[InstallerFile]:
        logger.debug("Getting patches for %s", installer.version)
        # get_update_installers() names the installer after the patch it applies
        patch_name = installer.version.removeprefix("GOG ")
        patch = self.get_update_versions(installer.service_appid, installer.runner).get(patch_name, [])
        links = [link for part in patch for link in self.query_download_links(part)]
        return self._format_links(installer, installer_file_id, links)

    def _format_links(
        self, installer: "LutrisInstaller", installer_file_id: str, links: list[dict]
    ) -> list[InstallerFile]:
        _installer_files = defaultdict(dict)  # keyed by filename
        for link in links:
            try:
                filename = link["filename"]
            except KeyError:
                logger.error("Invalid link: %s", link)
                raise
            if filename.lower().endswith(".xml"):
                if filename != installer_file_id:
                    filename = filename[:-4]
                _installer_files[filename]["checksum_url"] = link["url"]
                continue
            _installer_files[filename]["id"] = link["id"]
            _installer_files[filename]["url"] = link["url"]
            _installer_files[filename]["filename"] = filename
            _installer_files[filename]["alternate_filenames"] = link["alternate_filenames"]
            _installer_files[filename]["total_size"] = link["total_size"]
        files = []
        file_id_provided = False  # Only assign installer_file_id once
        for _file_id in _installer_files:
            installer_file = _installer_files[_file_id]
            if "url" not in installer_file:
                raise ValueError("Invalid installer file %s" % installer_file)
            filename = installer_file["filename"]
            if filename.lower().endswith((".exe", ".sh")) and not file_id_provided:
                file_id = installer_file_id
                file_id_provided = True
            else:
                file_id = _file_id
            files.append(
                InstallerFile(
                    installer.game_slug,
                    file_id,
                    {
                        "url": installer_file["url"],
                        "filename": installer_file["filename"],
                        "alternate_filenames": installer_file["alternate_filenames"],
                        "checksum_url": installer_file.get("checksum_url"),
                        "total_size": installer_file["total_size"],
                        "downloader_class": GOGDownloader,
                    },
                )
            )
        if not file_id_provided:
            raise UnavailableGameError(_("Unable to determine correct file to launch installer"))
        return files

    def get_installer_files(
        self, installer: "LutrisInstaller", installer_file_id: str
    ) -> list[InstallerFileCollection]:
        try:
            downloads = self.get_downloads(installer.service_appid)
        except HTTPError as err:
            raise UnavailableGameError(_("Couldn't load the downloads for this game")) from err
        links = self._get_installer_links(installer, downloads)
        if links:
            formatted = self._format_links(installer, installer_file_id, links)
            return [InstallerFileCollection(installer.game_slug, installer_file_id, formatted)]
        return []

    def read_file_checksum(self, file_path: str) -> tuple[str, str]:
        """Return the MD5 checksum for a GOG file
        Requires a GOG XML file as input
        This has yet to be used.
        """
        if not file_path.endswith(".xml"):
            raise ValueError("Pass a XML file to return the checksum")
        with open(file_path, encoding="utf-8") as checksum_file:
            checksum_content = checksum_file.read()
        root_elem = etree.fromstring(checksum_content)
        return str(root_elem.attrib["name"]), str(root_elem.attrib["md5"])

    def generate_installer(self, db_game: dict[str, Any]) -> dict[str, Any]:
        details = json.loads(db_game["details"])
        slug = details["slug"]
        platforms = [platform.casefold() for platform, is_supported in details["worksOn"].items() if is_supported]
        if "linux" in platforms:
            return self._generate_depot_installer(slug, "linux", db_game)
        else:
            return self._generate_depot_installer(slug, "wine", db_game)

    def generate_installers(self, db_game: dict[str, Any]) -> list[dict]:
        details = json.loads(db_game["details"])
        slug = details["slug"]
        platforms = [platform.casefold() for platform, is_supported in details["worksOn"].items() if is_supported]

        installers = []
        runners = self._get_runners(platforms)

        # GOG's ScummVM games run better with the ScummVM runner than under Wine
        if "wine" in runners and uses_gog_scummvm(db_game["appid"]):
            installers.append(self._generate_depot_installer(slug, "scummvm", db_game))

        # Likewise GOG's DOS games run better with the DOSBox runner than with GOG's DOSBox under Wine
        if "wine" in runners and self.uses_dosbox(db_game["appid"]):
            installers.append(self._generate_depot_installer(slug, "dosbox", db_game))

        # Depot-based installers (preferred)
        for runner in runners:
            installers.append(self._generate_depot_installer(slug, runner, db_game))

        # Offline installer fallback
        for runner in runners:
            inst = self._generate_installer(slug, runner, db_game)
            inst["version"] += " (offline installer)"
            installers.append(inst)

        if len({installer["runner"] for installer in installers}) > 1:
            for installer in installers:
                runner_human_name = get_runner_human_name(installer["runner"])
                installer["version"] += " " + (runner_human_name or installer["runner"])

        return installers

    @staticmethod
    def _get_runners(platforms: list[str]) -> list[str]:
        """Return the list of runner names for the given platforms."""
        runners = []
        if "linux" in platforms:
            runners.append("linux")
        if "windows" in platforms:
            runners.append("wine")
        return runners

    def _generate_depot_installer(self, slug: str, runner: str, db_game: dict[str, Any]) -> dict[str, Any]:
        """Generate an installer that uses gogdl depot downloads.
        The exe is not set here — gogdl_setup reads it from goggame-*.info
        after the download completes."""
        platform = "linux" if runner == "linux" else "windows"
        game_config = {}
        if runner == "wine":
            game_config["prefix"] = "$GAMEDIR/pfx"
        return {
            "name": db_game["name"],
            "version": "GOG",
            "slug": slug,
            "game_slug": self.get_installed_slug(db_game),
            "runner": runner,
            "gogid": db_game["appid"],
            "script": {
                "game": game_config,
                "installer": [
                    {
                        "gogdl_setup": {
                            "game_id": db_game["appid"],
                            "platform": platform,
                        }
                    },
                ],
            },
        }

    def _generate_installer(self, slug: str, runner: str, db_game: dict[str, Any]) -> dict[str, Any]:
        system_config = {}
        if runner == "linux":
            game_config = {"exe": AUTO_ELF_EXE}
            script = [
                {"extract": {"file": "goginstaller", "format": "zip", "dst": "$CACHE"}},
                {"merge": {"src": "$CACHE/data/noarch", "dst": "$GAMEDIR"}},
            ]
        else:
            game_config = {"exe": AUTO_WIN32_EXE}
            script = [
                {"autosetup_gog_game": "goginstaller"},
            ]
        return {
            "name": db_game["name"],
            "version": "GOG",
            "slug": slug,
            "game_slug": self.get_installed_slug(db_game),
            "runner": runner,
            "gogid": db_game["appid"],
            "script": {
                "game": game_config,
                "system": system_config,
                "files": [{"goginstaller": "N/A:Select the installer from GOG"}],
                "installer": script,
            },
        }

    def get_installed_runner_name(self, db_game: dict) -> str:
        platforms = [platform.casefold() for platform in self.get_game_platforms(db_game)]
        return "linux" if "linux" in platforms else "wine"

    def get_games_owned(self) -> dict:
        """Return IDs of games owned by user"""
        url = "{}/user/data/games".format(self.embed_url)
        return self.make_api_request(url)

    def get_dlc_installers(self, db_game: dict) -> list[dict]:
        """Return all available DLC installers for game"""
        appid = db_game["service_id"]
        runner_name = db_game.get("runner")
        install_dir = db_game.get("directory")

        filter_os = self.runner_to_os_dict.get(runner_name) if runner_name else None

        dlcs = self.get_game_dlcs(appid)

        # For depot-installed games, delegate DLC installation to gogdl.
        # The offline-installer path below assumes the base game's goginstaller
        # files exist and registry state was set up by the offline installer,
        # neither of which is true for depot installs.
        from lutris.util.gogdl import is_depot_installed

        if is_depot_installed(appid, install_dir=install_dir, runner=runner_name):
            return self._get_depot_dlc_installers(db_game, dlcs, runner_name)

        installers = []

        for dlc in dlcs:
            dlc_id = "gogdlc-%s" % dlc["slug"]

            # remove Mac installers for now
            installfiles = [
                installer for installer in dlc["downloads"].get("installers", []) if installer["os"] != "mac"
            ]

            for file in installfiles:
                file_os = file["os"].casefold()

                if filter_os and file_os and filter_os != file_os:
                    continue

                # supports linux
                if file_os == "linux":
                    runner = "linux"
                    script = [
                        {"extract": {"dst": "$CACHE/GOG", "file": dlc_id, "format": "zip"}},
                        {"merge": {"dst": "$GAMEDIR", "src": "$CACHE/GOG/data/noarch/"}},
                    ]
                else:
                    runner = "wine"
                    script = [{"task": {"name": "wineexec", "executable": dlc_id}}]

                installer = {
                    "name": db_game["name"],
                    # add runner in brackets - wrong installer can be run when this is not unique
                    "version": f"{dlc['title']} ({runner})",
                    "slug": dlc["slug"],
                    "description": "DLC for %s" % db_game["name"],
                    "game_slug": self.get_installed_slug(db_game),
                    "runner": runner,
                    "is_dlc": True,
                    "dlcid": dlc["id"],
                    "gogid": dlc["id"],
                    "script": {
                        "extends": db_game["installer_slug"],
                        "files": [{dlc_id: "N/A:Select the patch from GOG"}],
                        "installer": script,
                    },
                }
                installers.append(installer)

        return installers

    def _get_depot_dlc_installers(self, db_game: dict, dlcs: list[dict], runner_name: str | None) -> list[dict]:
        """Generate depot-based DLC installers that delegate to gogdl.
        gogdl operates on the base game's manifest and pulls in just the
        requested DLC's files into the existing install directory."""
        appid = db_game["service_id"]
        runner = runner_name or "wine"
        platform = "linux" if runner == "linux" else "windows"
        installers = []
        for dlc in dlcs:
            installers.append(
                {
                    "name": db_game["name"],
                    "version": f"{dlc['title']} (depot)",
                    "slug": dlc["slug"],
                    "description": _("DLC for %s (via GOG depot)") % db_game["name"],
                    "game_slug": self.get_installed_slug(db_game),
                    "runner": runner,
                    "is_dlc": True,
                    "dlcid": dlc["id"],
                    "gogid": dlc["id"],
                    "script": {
                        "extends": db_game["installer_slug"],
                        "installer": [
                            {
                                "gogdl_setup": {
                                    "game_id": appid,
                                    "platform": platform,
                                    "command": "download",
                                    "dlcs": str(dlc["id"]),
                                    "preserve_manifest": True,
                                }
                            },
                        ],
                    },
                }
            )
        return installers

    def get_dlc_installers_owned(self, db_game: dict) -> list[dict]:
        """Return DLC installers for owned DLC"""

        owned = self.get_games_owned()
        installers = self.get_dlc_installers(db_game)

        installers = [installer for installer in installers if installer["dlcid"] in owned["owned"]]

        return installers

    def get_dlc_installers_runner(self, db_game: dict, runner: str, only_owned: bool = True) -> list[dict]:
        """Return DLC installers for requested runner
        only_owned=True only return installers for owned DLC (default)"""
        if only_owned:
            installers = self.get_dlc_installers_owned(db_game)
        else:
            installers = self.get_dlc_installers(db_game)

        # only handle linux & wine for now
        if runner != "linux":
            runner = "wine"

        installers = [installer for installer in installers if installer["runner"] == runner]

        return installers

    def get_update_installers(self, db_game: dict) -> list[dict]:
        appid = db_game["service_id"]
        runner = db_game.get("runner")
        install_dir = db_game.get("directory")

        # For depot-installed games, generate a depot update installer
        from lutris.util.gogdl import is_depot_installed

        if is_depot_installed(appid, install_dir=install_dir, runner=runner):
            platform = "linux" if runner == "linux" else "windows"
            # Include currently-installed DLCs so they get updated alongside
            # the base game. Without this gogdl only refreshes base files;
            # passing "all" would surprise the user by installing every DLC
            # they own but hadn't chosen to install.
            from lutris.util.gog import find_installed_product_ids

            installed_dlc_ids = find_installed_product_ids(install_dir) - {str(appid)}

            def depot_installer(command: str, version: str, description: str) -> dict:
                gogdl_setup = {
                    "game_id": appid,
                    "platform": platform,
                    "command": command,
                }
                if installed_dlc_ids:
                    gogdl_setup["dlcs"] = ",".join(sorted(installed_dlc_ids))
                return {
                    "name": db_game["name"],
                    "description": description,
                    "slug": db_game["installer_slug"],
                    "game_slug": db_game["slug"],
                    "version": version,
                    "runner": runner or "wine",
                    "script": {
                        "extends": db_game["installer_slug"],
                        "installer": [{"gogdl_setup": gogdl_setup}],
                    },
                }

            # Repair rides along with updates: it's rarely needed, and it is the
            # way out when an update left files missing or damaged.
            return [
                depot_installer("update", "GOG depot update", _("Update via GOG depot (incremental)")),
                depot_installer(
                    "repair", "GOG depot repair", _("Verify game files and re-download any that are damaged")
                ),
            ]

        # Fallback: offline installer patch-based updates
        patch_versions = self.get_update_versions(appid, runner)
        patch_installers = []
        for patch_name, patch in patch_versions.items():
            size = human_size(sum(part["total_size"] for part in patch))
            patch_id = "gogpatch-%s" % slugify(patch_name)
            if runner == "linux":
                # Linux patches are MojoSetup archives, like the Linux installers and DLC
                patch_runner = "linux"
                patch_script = [
                    {"extract": {"file": patch_id, "format": "zip", "dst": "$CACHE/GOG"}},
                    {"merge": {"src": "$CACHE/GOG/data/noarch/", "dst": "$GAMEDIR"}},
                ]
            else:
                patch_runner = "wine"
                patch_script = [{"task": {"name": "wineexec", "executable": patch_id}}]
            installer = {
                "name": db_game["name"],
                "description": patch_name + " " + size,
                "slug": db_game["installer_slug"],
                "game_slug": db_game["slug"],
                # This must be unique, as the installer window picks the script by version;
                # get_patch_files() also uses it to find the patch.
                "version": "GOG " + patch_name,
                "runner": patch_runner,
                "script": {
                    "extends": db_game["installer_slug"],
                    "files": [{patch_id: "N/A:Select the patch from GOG"}],
                    "installer": patch_script,
                },
            }
            patch_installers.append(installer)
        return patch_installers

    def get_store_url(self, db_game: dict) -> str:
        details = db_game.get("details")
        if details:
            slug = json.loads(details).get("slug")
            if slug:
                return f"https://www.gog.com/game/{slug}"
        return ""

    def get_game_platforms(self, db_game: dict) -> list[str]:
        details = db_game.get("details")
        if details:
            worksOn = json.loads(details).get("worksOn")
            if worksOn is not None:
                return [name for name, works in worksOn.items() if works]
        return []

    def get_game_release_date(self, db_game: dict):
        details = db_game.get("details")
        if details:
            release_date = json.loads(details).get("releaseDate")
            if release_date is not None:
                date = release_date.get("date")
                # GoG stores unknown release dates as a negative date
                if date is not None and isinstance(date, str) and date[0] != "-":
                    # Return as YYYY-MM-DD
                    return date[:10]
        return ""
