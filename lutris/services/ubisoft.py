"""Ubisoft Connect service"""

import glob
import json
import os
import shutil
from gettext import gettext as _
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from gi.repository import Gio

from lutris import settings
from lutris.config import LutrisConfig, write_game_config
from lutris.database.games import add_game, get_game_by_field, update_existing
from lutris.database.services import ServiceGameCollection
from lutris.game import Game
from lutris.services.base import SERVICE_LOGIN, SERVICE_LOGOUT, AuthTokenExpiredError, OnlineService
from lutris.services.lutris import sync_media
from lutris.services.service_game import ServiceGame
from lutris.services.service_media import ServiceMedia
from lutris.util.log import logger
from lutris.util.strings import slugify
from lutris.util.ubisoft import consts
from lutris.util.ubisoft.client import UbisoftConnectClient
from lutris.util.ubisoft.helpers import get_ubisoft_registry
from lutris.util.ubisoft.parser import UbisoftParser
from lutris.util.ubisoft.vdat import VdatError, VdatUnavailableError, iter_protobuf_fields, read_vdat
from lutris.util.wine.prefix import WinePrefixManager


class UbisoftCover(ServiceMedia):
    """Ubisoft connect cover art"""

    service = "ubisoft"
    size = (160, 186)
    dest_path = os.path.join(settings.CACHE_DIR, "ubisoft/covers")
    file_patterns = ["%s.jpg"]
    api_field = "thumbImage"
    url_pattern = "https://static3.cdn.ubi.com/orbit/uplay_launcher_3_0/assets/%s"

    def get_media_url(self, details: dict[str, Any]) -> str | None:
        # First try coverUrl from the API (available for games fetched via GraphQL)
        if details.get("coverUrl"):
            return details["coverUrl"]
        # Fall back to thumbImage from local config files (for locally parsed games)
        if details.get(self.api_field):
            return self.url_pattern % details[self.api_field]
        # No image available - this is expected for some games
        return None

    def download(self, slug, url):
        if url.startswith("http"):
            return super().download(slug, url)
        if not url.endswith(".jpg"):
            return
        ubi_game = get_game_by_field("ubisoft-connect", "slug")
        if not ubi_game:
            return
        base_dir = ubi_game["directory"]
        asset_file = os.path.join(
            base_dir, "drive_c/Program Files (x86)/Ubisoft/Ubisoft Game Launcher/cache/assets", url
        )
        cache_path = os.path.join(self.dest_path, self.get_filename(slug))
        if os.path.exists(asset_file):
            shutil.copy(asset_file, cache_path)
        else:
            logger.warning("No thumbnail in %s", asset_file)


class UbisoftGame(ServiceGame):
    """Service game for games from Ubisoft connect"""

    service = "ubisoft"

    @classmethod
    def new_from_api(cls, payload):
        """Convert an Ubisoft game to a service game"""
        service_game = cls()
        service_game.appid = payload["spaceId"] or payload["installId"]
        service_game.slug = slugify(payload["name"])
        service_game.name = payload["name"]
        service_game.details = json.dumps(payload)
        return service_game


class UbisoftConnectService(OnlineService):
    """Service class for Ubisoft Connect"""

    id = "ubisoft"
    name = _("Ubisoft Connect")
    icon = "ubisoft"
    runner = "wine"
    client_installer = "ubisoft-connect"
    browser_size = (460, 690)
    login_window_width = 460
    login_window_height = 690
    cookies_path = os.path.join(settings.CACHE_DIR, "ubisoft/.auth")
    token_path = os.path.join(settings.CACHE_DIR, "ubisoft/.token")
    cache_path = os.path.join(settings.CACHE_DIR, "ubisoft/library/")
    login_url = consts.LOGIN_URL
    redirect_uris = ["https://connect.ubisoft.com/change_domain/"]
    scripts = {
        "https://connect.ubisoft.com/ready": ('window.location.replace("https://connect.ubisoft.com/change_domain/");'),
        "https://connect.ubisoft.com/change_domain/": (
            'window.location.replace(localStorage.getItem("PRODloginData") +","+ '
            'localStorage.getItem("PRODrememberMe") +"," + localStorage.getItem("PRODlastProfile"));'
        ),
    }
    medias = {
        "cover": UbisoftCover,
    }
    default_format = "cover"

    def __init__(self):
        super().__init__()
        self.client = UbisoftConnectClient(self)

    def auth_lost(self):
        SERVICE_LOGOUT.fire(self)

    def login_callback(self, credentials):
        """Called after the user has logged in successfully"""
        logger.info("Login to Ubisoft Connect sucessful")
        url = credentials[len("https://connect.ubisoft.com/change_domain/") :]
        unquoted_url = unquote(url)
        storage_jsons = json.loads("[" + unquoted_url + "]")
        user_data = self.client.authorise_with_local_storage(storage_jsons)
        logger.debug("Ubisoft user data: %s", user_data)
        self.client.set_auth_lost_callback(self.auth_lost)
        SERVICE_LOGIN.fire(self)
        return (user_data["userId"], user_data["username"])

    def is_connected(self):
        res = self.is_authenticated()
        logger.debug("Ubisoft Connect is connected: %s", res)
        return res

    def get_configurations(self):
        ubi_game = get_game_by_field("ubisoft-connect", "slug")
        if not ubi_game:
            return None

        base_dir = ubi_game["directory"]

        """Define potential relative paths for configuration files across different launcher versions"""
        possible_paths = [
            "drive_c/Program Files (x86)/Ubisoft/Ubisoft Game Launcher/cache/configuration/configurations",
            "drive_c/users/*/AppData/Local/Ubisoft Game Launcher/cache/configuration/configurations",
        ]
        # Ubisoft Connect 175 and later encrypt the file, and add an extension
        possible_paths += [path + ".vdat" for path in possible_paths]

        all_valid_files = []

        """Iterate through patterns to find all matching files on the system"""
        for path_pattern in possible_paths:
            full_pattern = os.path.join(base_dir, path_pattern)
            matching_paths = glob.glob(full_pattern)

            """Filter results to ensure we only collect actual files (ignoring directories)"""
            for p in matching_paths:
                if os.path.isfile(p):
                    all_valid_files.append(p)

        """Log all discovered candidates for debugging purposes"""
        for f in all_valid_files:
            logger.debug("Found config file candidate: %s", f)

        """Read the most recently modified file. If it can't be decrypted, an older one is better than nothing"""
        for path in sorted(all_valid_files, key=os.path.getmtime, reverse=True):
            logger.debug("Loading configuration from: %s", path)
            if path.endswith(".vdat"):
                content = self._read_vdat(path, base_dir)
                if content is None:
                    continue
                return content
            with open(path, "rb") as f:
                return f.read()

        """Fallback if no readable configuration files were detected"""
        logger.info("No readable Ubisoft configuration file found in %s", base_dir)
        return None

    def _read_vdat(self, path: str, base_dir: str) -> bytes | None:
        """Decrypt a cache file of Ubisoft Connect. If that fails, it's logged and None is
        returned, so the games from the web API are still listed."""
        # The key depends on the Windows user, whose name is that of the folder
        pattern = os.path.join(base_dir, "drive_c/users/*/AppData/Local/Ubisoft Game Launcher")
        launcher_dirs = [(Path(launcher_dir).parts[-4], launcher_dir) for launcher_dir in glob.glob(pattern)]
        try:
            return read_vdat(path, launcher_dirs)
        except VdatUnavailableError as ex:
            # Expected without the optional cryptography package, so a traceback would only be noise
            logger.warning("Can't decrypt %s: %s", path, ex)
            return None
        except VdatError as ex:
            logger.exception("Can't decrypt %s: %s", path, ex)
            return None

    def get_owned_install_ids(self) -> set[str] | None:
        """Return the install IDs of everything the user owns according to Ubisoft Connect, or None
        if that's unknown. The configuration file has games the user doesn't own, too."""
        ubi_game = get_game_by_field("ubisoft-connect", "slug")
        if not ubi_game:
            return None

        base_dir = ubi_game["directory"]
        launcher_dirs = (
            "drive_c/Program Files (x86)/Ubisoft/Ubisoft Game Launcher",
            "drive_c/users/*/AppData/Local/Ubisoft Game Launcher",
        )
        ownership_files = []
        for launcher_dir in launcher_dirs:
            # There is one file per account
            file_path = os.path.join(base_dir, launcher_dir, "cache/ownership", f"{self.client.user_id}.vdat")
            ownership_files += glob.glob(file_path)
        if not ownership_files:
            return None

        ownership_data = self._read_vdat(max(ownership_files, key=os.path.getmtime), base_dir)
        if ownership_data is None:
            return None
        try:
            install_ids = set()
            for number, record in iter_protobuf_fields(ownership_data):
                if number == 1 and isinstance(record, bytes):
                    install_ids.add(str(dict(iter_protobuf_fields(record)).get(1)))
            return install_ids
        except (ValueError, IndexError) as ex:
            logger.exception("Can't read the games owned on Ubisoft Connect: %s", ex)
            return None

    @staticmethod
    def _is_pc_game(game: dict[str, Any]) -> bool:
        """The web API also returns games that are only owned on a console"""
        meta = (game.get("viewer") or {}).get("meta") or {}
        platforms = [platform for group in meta.get("ownedPlatformGroups") or [] for platform in group]
        return not platforms or any(platform.get("type") == "PC" for platform in platforms)

    def load(self):
        try:
            self.client.authorise_with_stored_credentials(self.load_credentials())
        except RuntimeError as ex:
            # The sidebar logs out and back in when it sees this error
            raise AuthTokenExpiredError(str(ex)) from ex
        response = self.client.get_club_titles()
        games = response["data"]["viewer"]["ownedGames"].get("nodes", [])
        ubi_games = []
        cover_urls = {}
        names = {}
        for game in games:
            if not self._is_pc_game(game):
                continue
            cover_urls[game["spaceId"]] = game.get("coverUrl")
            names[game["spaceId"]] = game["name"]
            ubi_game = UbisoftGame.new_from_api(game)
            ubi_game.save()
            ubi_games.append(ubi_game)
        configuration_data = self.get_configurations()
        owned_install_ids = self.get_owned_install_ids()
        local_games = list(UbisoftParser().parse_games(configuration_data))
        if owned_install_ids is not None:
            # Editions of a game can share their space ID, which is our appid. The web API only tells
            # us the space ID, so it can't tell which edition is owned if the ownership file does.
            owned_games = [game for game in local_games if game["installId"] in owned_install_ids]
            owned_space_ids = {game["spaceId"] for game in owned_games}
            local_games = owned_games + [
                game for game in local_games if game["spaceId"] in cover_urls and game["spaceId"] not in owned_space_ids
            ]
        for game in local_games:
            space_id = game["spaceId"]
            # This replaces the game from the web API, but the local file has no cover URL
            game["coverUrl"] = cover_urls.get(space_id)
            # The local file can lack a usable name, and a game can't be listed without one
            game["name"] = game["name"] or names.get(space_id)
            if not game["name"]:
                continue
            ubi_game = UbisoftGame.new_from_api(game)
            ubi_game.save()
            ubi_games.append(ubi_game)
        return ubi_games

    @property
    def credential_files(self):
        """Return a list of all files used for authentication"""
        return [self.token_path]

    def store_credentials(self, credentials):
        if not os.path.exists(os.path.dirname(self.token_path)):
            logger.debug("Creating Ubisoft credentials path: %s", self.token_path)
            os.mkdir(os.path.dirname(self.token_path))

        logger.debug("Writing Ubisoft credentials to %s", self.token_path)
        with open(self.token_path, "w", encoding="utf-8") as auth_file:
            auth_file.write(json.dumps(credentials, indent=2))

    def load_credentials(self):
        logger.debug("Loading credentials from %s", self.token_path)
        with open(self.token_path, encoding="utf-8") as auth_file:
            credentials = json.load(auth_file)
        return credentials

    def install_from_ubisoft(self, ubisoft_connect, game):
        app_name = game["name"]

        lutris_game_id = slugify(game["name"]) + "-" + self.id
        existing_game = get_game_by_field(lutris_game_id, "installer_slug")
        if existing_game and existing_game["installed"] == 1:
            logger.debug("Ubisoft Connect game %s installed in Lutris", app_name)
            return
        logger.debug("Installing Ubisoft Connect game %s", app_name)
        game_config = LutrisConfig(game_config_id=ubisoft_connect["configpath"]).game_level
        details = json.loads(game["details"])
        launch_id = details.get("launchId") or details.get("installId") or details.get("spaceId")
        game_config["game"]["args"] = f"uplay://launch/{launch_id}"
        configpath = write_game_config(lutris_game_id, game_config)
        slug = self.get_installed_slug(game)
        if existing_game:
            update_existing(
                id=existing_game["id"],
                name=game["name"],
                runner=self.runner,
                slug=slug,
                directory=ubisoft_connect["directory"],
                installed=1,
                installer_slug=lutris_game_id,
                configpath=configpath,
                service=self.id,
                service_id=game["appid"],
            )
            return existing_game["id"]
        add_game(
            name=game["name"],
            runner=self.runner,
            slug=slug,
            directory=ubisoft_connect["directory"],
            installed=1,
            installer_slug=lutris_game_id,
            configpath=configpath,
            service=self.id,
            service_id=game["appid"],
        )
        return slug

    def add_installed_games(self):
        ubisoft_connect = get_game_by_field(self.client_installer, "slug")
        if not ubisoft_connect:
            logger.warning("Ubisoft Connect not installed")
            return
        prefix_path = ubisoft_connect["directory"].split("drive_c")[0]
        prefix = WinePrefixManager(prefix_path)
        installed_slugs = []
        for game in ServiceGameCollection.get_for_service(self.id):
            details = json.loads(game["details"])
            install_path = get_ubisoft_registry(prefix, details.get("registryPath"))
            exe = get_ubisoft_registry(prefix, details.get("exe"))
            if install_path and exe:
                slug = self.install_from_ubisoft(ubisoft_connect, game)
                if slug:
                    installed_slugs.append(slug)
        logger.debug("Syncing media for %s games", len(installed_slugs))
        sync_media(installed_slugs)

    def generate_installer(self, db_game, ubi_db_game):
        ubisoft_connect = Game(ubi_db_game["id"])
        uc_exe = ubisoft_connect.config.game_config["exe"]
        if not os.path.isabs(uc_exe):
            uc_exe = os.path.join(ubisoft_connect.config.game_config["prefix"], uc_exe)
        details = json.loads(db_game["details"])
        launch_id = details.get("launchId") or details.get("installId") or details.get("spaceId")
        install_id = details.get("installId") or details.get("launchId") or details.get("spaceId")
        return {
            "name": db_game["name"],
            "version": self.name,
            "slug": slugify(db_game["name"]) + "-" + self.id,
            "game_slug": self.get_installed_slug(db_game),
            "runner": self.get_installed_runner_name(db_game),
            "appid": db_game["appid"],
            "script": {
                "requires": self.client_installer,
                "game": {
                    "args": f"uplay://launch/{launch_id}",
                },
                "installer": [
                    {
                        "task": {
                            "name": "wineexec",
                            "executable": uc_exe,
                            "args": f"uplay://install/{install_id}",
                            "prefix": ubisoft_connect.config.game_config["prefix"],
                            "description": (
                                "Ubisoft will now open and install %s. "
                                "Close Ubisoft Connect to complete the install process."
                            )
                            % db_game["name"],
                        }
                    }
                ],
            },
        }

    def get_installed_runner_name(self, db_game):
        return self.runner

    def install(self, db_game):
        """Install a game or Ubisoft Connect if not already installed"""
        ubisoft_connect = get_game_by_field(self.client_installer, "slug")
        application = Gio.Application.get_default()
        if not ubisoft_connect or not ubisoft_connect["installed"]:
            logger.warning("Ubisoft Connect (%s) not installed", self.client_installer)
            application.show_lutris_installer_window(game_slug=self.client_installer)
        else:
            application.show_installer_window(
                [self.generate_installer(db_game, ubisoft_connect)], service=self, appid=db_game["appid"]
            )
