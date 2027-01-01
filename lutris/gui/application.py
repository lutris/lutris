# pylint: disable=wrong-import-position
# pylint: disable=too-many-lines
#
# Copyright (C) 2009 Mathieu Comandon <mathieucomandon@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

import json
import logging
import os
import signal
import sys
import tempfile
import types
from collections.abc import Callable
from datetime import datetime, timedelta
from gettext import gettext as _
from typing import TYPE_CHECKING, Any, Type, TypeVar

import yaml
from gi.repository import Gdk, Gio, GLib, Gtk

from lutris import settings
from lutris.api import get_runners, parse_installer_url
from lutris.database import games as games_db
from lutris.database import categories as categories_db
from lutris.database.services import ServiceGameCollection
from lutris.exception_backstops import init_exception_backstops
from lutris.exceptions import DirectoryNotFoundError
from lutris.game import GAME_START, GAME_STOPPED, Game, export_game, import_game
from lutris.gui.dialogs import Dialog, ErrorDialog, InstallOrPlayDialog, NoticeDialog, display_error
from lutris.gui.dialogs.delegates import CommandLineUIDelegate, InstallUIDelegate, LaunchUIDelegate
from lutris.gui.dialogs.issue import IssueReportWindow
from lutris.gui.download_queue import DOWNLOAD_QUEUE_COMPLETED
from lutris.gui.installerwindow import INSTALLATION_COMPLETED, INSTALLATION_FAILED, InstallerWindow
from lutris.gui.widgets.status_icon import LutrisStatusIcon
from lutris.gui.widgets.utils import reraise_window
from lutris.installer import InstallationKind, get_installers
from lutris.migrations import migrate
from lutris.monitored_command import exec_command
from lutris.runners import InvalidRunnerError, RunnerInstallationError, get_runner_names, import_runner
from lutris.services import get_enabled_services
from lutris.startup import init_lutris, run_all_checks
from lutris.style_manager import StyleManager
from lutris.util import datapath, log, resources
from lutris.util.download_cache import sweep_installer_cache
from lutris.util.http import HTTPError, Request
from lutris.util.jobs import schedule_at_idle
from lutris.util.log import file_handler, logger
from lutris.util.savesync import save_check, show_save_stats, upload_save
from lutris.util.steam.appmanifest import AppManifest, get_appmanifests
from lutris.util.steam.config import get_steamapps_dirs

from ..util.busy import BusyAsyncCall
from ..util.standalone_scripts import generate_script
from .lutriswindow import LutrisWindow

LUTRIS_EXPERIMENTAL_FEATURES_ENABLED = os.environ.get("LUTRIS_EXPERIMENTAL_FEATURES_ENABLED") == "1"

if TYPE_CHECKING:
    from lutris.api import InstallerInfoDict
    from lutris.database.games import DbGameDict
    from lutris.database.services import DBServiceGame
    from lutris.services.base import BaseService

    GtkWindowType = TypeVar("GtkWindowType", bound=Gtk.Window)


class LutrisApplication(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id="net.lutris.Lutris",
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
            register_session=True,
        )

        # Prepare the backstop logic just before the first emission hook (or connection) is
        # established; this will apply to all connections from this point forward.
        init_exception_backstops()

        GAME_START.register(self.on_game_start)
        GAME_STOPPED.register(self.on_game_stopped)
        settings.SETTINGS_CHANGED.register(self.on_settings_changed)
        INSTALLATION_COMPLETED.register(self.on_install_ended)
        INSTALLATION_FAILED.register(self.on_install_ended)
        DOWNLOAD_QUEUE_COMPLETED.register(self.on_download_queue_completed)
        self.connect("window-removed", self.on_window_removed)

        GLib.set_application_name(_("Lutris"))
        GLib.set_prgname("net.lutris.Lutris")
        self.force_updates = False
        self.css_provider = Gtk.CssProvider.new()
        self.window: LutrisWindow | None = None

        self._running_games = []
        self.tray = None

        self.quit_on_game_exit = False
        self.style_manager = StyleManager()

        if os.geteuid() == 0:
            NoticeDialog(_("Do not run Lutris as root."))
            sys.exit(2)

        try:
            self.css_provider.load_from_path(os.path.join(datapath.get(), "ui", "lutris.css"))
        except GLib.Error as e:
            logger.exception(e)

        if hasattr(self, "add_main_option"):
            self.add_arguments()
        else:
            ErrorDialog(_("Your Linux distribution is too old. Lutris won't function properly."))

    def add_arguments(self) -> None:
        if hasattr(self, "set_option_context_summary"):
            self.set_option_context_summary(
                _(
                    "Run a game directly by adding the parameter lutris:rungame/game-identifier.\n"
                    "If several games share the same identifier you can use the numerical ID "
                    "(displayed when running lutris --list-games) and add "
                    "lutris:rungameid/numerical-id.\n"
                    "To install a game, add lutris:install/game-identifier."
                )
            )
        else:
            logger.warning("GLib.set_option_context_summary missing, was added in GLib 2.56 (Released 2018-03-12)")
        self.add_main_option(
            "version",
            ord("v"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Print the version of Lutris and exit"),
            None,
        )
        self.add_main_option(
            "debug",
            ord("d"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Show debug messages"),
            None,
        )
        self.add_main_option(
            "install",
            ord("i"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Install a game from a yml file"),
            None,
        )
        self.add_main_option(
            "force",
            ord("f"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Force updates"),
            None,
        )
        self.add_main_option(
            "output-script",
            ord("b"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Generate a bash script to run a game without the client"),
            None,
        )
        self.add_main_option(
            "exec",
            ord("e"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Execute a program with the Lutris Runtime"),
            None,
        )
        self.add_main_option(
            "list-games",
            ord("l"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List all games in database"),
            None,
        )
        self.add_main_option(
            "category",
            ord("c"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Filter games by category"),
            None,
        )
        self.add_main_option(
            "installed",
            ord("o"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Only list installed games"),
            None,
        )
        self.add_main_option(
            "list-steam-games",
            ord("s"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List available Steam games"),
            None,
        )
        self.add_main_option(
            "list-steam-folders",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List all known Steam library folders"),
            None,
        )
        self.add_main_option(
            "list-runners",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List all known runners"),
            None,
        )
        self.add_main_option(
            "list-wine-versions",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List all known Wine versions"),
            None,
        )
        self.add_main_option(
            "list-all-service-games",
            ord("a"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("List all games for all services in database"),
            None,
        )
        self.add_main_option(
            "list-service-games",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("List all games for provided service in database"),
            None,
        )
        self.add_main_option(
            "install-runner",
            ord("r"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Install a Runner. For wine/libretro a version/core can be specified. e.g: wine:wine-staging-wow64"),
            "<name>[:<version>]",
        )
        self.add_main_option(
            "uninstall-runner",
            ord("u"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Uninstall a Runner. For wine/libretro a version/core can be specified. e.g: libretro:mgba"),
            "<name>[:<version>]",
        )
        self.add_main_option(
            "game-config",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Output game config data as YAML. Use --json to output as JSON instead."),
            "<game-id-or-slug>",
        )
        self.add_main_option(
            "export",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Export a game"),
            None,
        )
        self.add_main_option(
            "import",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Import a game"),
            None,
        )
        if LUTRIS_EXPERIMENTAL_FEATURES_ENABLED:
            self.add_main_option(
                "save-stats",
                0,
                GLib.OptionFlags.NONE,
                GLib.OptionArg.STRING,
                _("Show statistics about a game saves"),
                None,
            )
            self.add_main_option(
                "save-upload",
                0,
                GLib.OptionFlags.NONE,
                GLib.OptionArg.STRING,
                _("Upload saves"),
                None,
            )
            self.add_main_option(
                "save-check",
                0,
                GLib.OptionFlags.NONE,
                GLib.OptionArg.STRING,
                _("Verify status of save syncing"),
                None,
            )

        self.add_main_option(
            "dest",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Destination path for export"),
            None,
        )
        self.add_main_option(
            "json",
            ord("j"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Display the list of games in JSON format"),
            None,
        )
        self.add_main_option(
            "reinstall",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Reinstall game"),
            None,
        )
        self.add_main_option("submit-issue", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, _("Submit an issue"), None)
        self.add_main_option(
            "launch-config-name",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Specify launch config to use for lutris:rungame/game-identifier and lutris:rungameid/numerical-id."),
            None,
        )
        self.add_main_option(
            "launch-args-append",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING_ARRAY,
            _("Launch Arguments to forward to game. Arguments are appended after regular args"),
            None,
        )
        self.add_main_option(
            GLib.OPTION_REMAINING,
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING_ARRAY,
            _("URI to open"),
            "URI",
        )

    def do_startup(self) -> None:  # pylint: disable=arguments-differ
        """Sets up the application on first start."""
        Gtk.Application.do_startup(self)
        file_handler.doRollover()
        signal.signal(signal.SIGINT, signal.SIG_DFL)

        action = Gio.SimpleAction.new("quit")
        action.connect("activate", lambda *x: self.quit())
        self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Primary>q"])

    def do_activate(self) -> None:  # pylint: disable=arguments-differ
        if not self.window:
            self.window = LutrisWindow(application=self)
            display = Gdk.Display.get_default()
            if display:
                Gtk.StyleContext.add_provider_for_display(
                    display, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
                )

    def start_runtime_updates(self) -> None:
        if os.environ.get("LUTRIS_SKIP_INIT"):
            logger.debug("Skipping initialization")
        elif not self.window:
            logger.error("Runtime updates can't be started with a LutrisWindow.")
        else:
            self.window.start_runtime_updates(self.force_updates)

    def get_window_key(self, **kwargs: Any) -> str:
        if kwargs.get("appid"):
            return str(kwargs["appid"])
        if kwargs.get("runner"):
            return str(kwargs["runner"].name)
        if kwargs.get("installers"):
            installer: dict[str, Any] = kwargs["installers"][0]
            return installer.get("slug") or installer.get("game_slug") or "Malformed script"
        if kwargs.get("game"):
            return str(kwargs["game"].id)
        return str(kwargs)

    def _find_window(self, window_class: Type["GtkWindowType"], window_key: str) -> "GtkWindowType | None":
        """Linear scan of application windows to find one that matches the given class and key."""
        for existing in self.get_windows():
            if isinstance(existing, window_class) and getattr(existing, "_app_window_key", None) == window_key:
                return existing
        return None

    def show_window(
        self,
        window_class: Type["GtkWindowType"],
        update_function: Callable[["GtkWindowType"], None] | None = None,
        **kwargs: Any,
    ) -> "GtkWindowType":
        """Instantiate a window keeping 1 instance max

        Params:
            window_class (Gtk.Window): class to create the instance from
            update_function (Callable): Function to initialize or update the window (if possible before being shown)
            kwargs (dict): Additional arguments to pass to the instanciated window

        Returns:
            Gtk.Window: the existing window instance or a newly created one
        """
        window_key = self.get_window_key(**kwargs)
        existing = self._find_window(window_class, window_key)
        if existing:
            reraise_window(existing)
            if update_function:
                update_function(existing)
            return existing

        if issubclass(window_class, Gtk.ApplicationWindow):
            window_inst: "GtkWindowType" = window_class(application=self, **kwargs)
        else:
            if "parent" in kwargs or not self.window:
                window_inst: "GtkWindowType" = window_class(**kwargs)
            else:
                window_inst: "GtkWindowType" = window_class(parent=self.window, **kwargs)  # type: ignore[call-arg]
            window_inst.set_application(self)

        window_inst._app_window_key = window_key  # type: ignore[attr-defined]
        if update_function:
            update_function(window_inst)
        window_inst.present()
        return window_inst

    def show_installer_window(
        self,
        installers: list[dict[str, Any]],
        service: "BaseService" = None,
        appid: str | None = None,
        installation_kind: InstallationKind = InstallationKind.INSTALL,
    ) -> None:
        self.show_window(
            InstallerWindow, installers=installers, service=service, appid=appid, installation_kind=installation_kind
        )

    def show_lutris_installer_window(self, game_slug: str) -> None:
        def on_installers_ready(installers: list[dict[str, Any]], error: BaseException) -> None:
            if error and self.window:
                display_error(error, parent=self.window)
            elif installers:
                self.show_installer_window(installers)
            else:
                ErrorDialog(_("No installer available."), parent=self.window)

        BusyAsyncCall(get_installers, on_installers_ready, game_slug=game_slug)

    @staticmethod
    def _print(command_line: Gio.ApplicationCommandLine, string: str) -> None:
        # Workaround broken pygobject bindings
        command_line.do_print_literal(command_line, string + "\n")  # type: ignore

    def do_handle_local_options(self, options: GLib.VariantDict) -> int:
        # Text only commands

        # Print Lutris version and exit
        if options.contains("version"):
            executable_name = os.path.basename(sys.argv[0])
            print(executable_name + "-" + settings.VERSION)
            logger.setLevel(logging.NOTSET)
            return 0
        return -1  # continue command line processes

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:  # noqa: C901  # pylint: disable=arguments-differ
        # pylint: disable=too-many-locals,too-many-return-statements,too-many-branches
        # pylint: disable=too-many-statements
        options = command_line.get_options_dict()

        # Use stdout to output logs, only if no command line argument is
        # provided.
        argc = len(sys.argv) - 1
        if "-d" in sys.argv or "--debug" in sys.argv:
            argc -= 1
        if not argc:
            # Switch back the log output to stderr (the default in Python)
            # to avoid messing with any output from command line options.
            log.console_handler.setStream(sys.stderr)

        # Set up logger
        if options.contains("debug"):
            log.console_handler.setFormatter(log.DEBUG_FORMATTER)
            logger.setLevel(logging.DEBUG)

        if options.contains("force"):
            self.force_updates = True

        logger.info("Starting Lutris %s", settings.VERSION)
        init_lutris()
        migrate()

        run_all_checks(async_ops=not argc)
        # When Lutris is already running, this runs in that process; relative paths
        # are relative to the directory of the command, not of that process.
        command_cwd = command_line.get_cwd() or os.getcwd()
        if option := options.lookup_value("dest"):
            dest_dir = os.path.join(command_cwd, option.get_string())
        else:
            dest_dir = None

        if option := options.lookup_value("output-script"):
            searchstring = option.get_string()
            export_script_game = (
                games_db.get_game_by_field(searchstring, "id")
                or games_db.get_game_by_field(searchstring, "slug")
                or games_db.get_game_by_field(searchstring, "installer_slug")
            )

            if not export_script_game or not export_script_game["id"]:
                logger.warning(
                    "No valid game (%s) provided to generate the script. Use the -l option to find suitable games!",
                    searchstring,
                )
                return 1
            script_path = os.path.join(dest_dir or command_cwd, f"{export_script_game['slug']}.sh")
            generate_script(logger, self.launch_ui_delegate, export_script_game, script_path)
            return 0

        # List game
        if options.contains("list-games"):
            filters = {"installed": 1} if options.contains("installed") else {}
            if options.contains("category"):
                category_name = options.lookup_value("category").get_string()
                game_ids = categories_db.get_game_ids_for_categories(included_category_names=[category_name])
                game_list = games_db.get_games_by_ids(game_ids)
                if filters.get("installed"):
                    game_list = [g for g in game_list if g["installed"]]
            else:
                game_list = games_db.get_games(filters=filters or None)

            if options.contains("json"):
                self.print_game_json(command_line, game_list)
            else:
                self.print_game_list(command_line, game_list)
            return 0

        # List specified service games
        if option := options.lookup_value("list-service-games"):
            service = option.get_string()
            game_list = games_db.get_games(filters={"installed": 1, "service": service})
            service_game_list = ServiceGameCollection.get_for_service(service)
            for db_game in service_game_list:
                db_game["installed"] = any(("service_id", db_game["appid"]) in item.items() for item in game_list)
            if options.contains("installed"):
                service_game_list = [d for d in service_game_list if d["installed"]]
            if options.contains("json"):
                self.print_service_game_json(command_line, service_game_list)
            else:
                self.print_service_game_list(command_line, service_game_list)
            return 0

        # List all service games
        if options.contains("list-all-service-games"):
            game_list = games_db.get_games(filters={"installed": 1})
            service_game_list = ServiceGameCollection.get_service_games()
            for db_game in service_game_list:
                db_game["installed"] = any(
                    ("service_id", db_game["appid"]) in item.items()
                    for item in game_list
                    if item["service"] == db_game["service"]
                )
            if options.contains("installed"):
                service_game_list = [d for d in service_game_list if d["installed"]]
            if options.contains("json"):
                self.print_service_game_json(command_line, service_game_list)
            else:
                self.print_service_game_list(command_line, service_game_list)
            return 0

        # List Steam games
        if options.contains("list-steam-games"):
            self.print_steam_list(command_line)
            return 0

        # List Steam folders
        if options.contains("list-steam-folders"):
            self.print_steam_folders(command_line)
            return 0

        # List Runners
        if options.contains("list-runners"):
            self.print_runners()
            return 0

        # List Wine Runners
        if options.contains("list-wine-versions"):
            self.print_wine_runners()
            return 0

        # install Runner
        if option := options.lookup_value("install-runner"):
            runner = option.get_string()
            self.install_runner(runner)
            return 0

        # Uninstall Runner
        if option := options.lookup_value("uninstall-runner"):
            runner = option.get_string()
            self.uninstall_runner(runner)
            return 0

        # Output game config
        if option := options.lookup_value("game-config"):
            game_slug = option.get_string()
            db_game = games_db.get_game_by_field(game_slug, "id") or games_db.get_game_by_field(game_slug, "slug")
            if not db_game:
                self._print(command_line, _('Game "%s" could not be found') % game_slug)
                return 1

            game = Game(str(db_game["id"]))
            game_config = game.config.game_level if game.config else {}
            if options.contains("json"):
                self.print_game_config_json(command_line, game_config)
            else:
                self.print_game_config_yaml(command_line, game_config)
            return 0

        # Export game to script
        if option := options.lookup_value("export"):
            slug = option.get_string()
            if not dest_dir:
                print("No destination dir given")
            else:
                export_game(slug, dest_dir)
            return 0

        if option := options.lookup_value("import"):
            filepath = option.get_string()
            if not dest_dir:
                print("No destination dir given")
            else:
                import_game(filepath, dest_dir)
            return 0

        if LUTRIS_EXPERIMENTAL_FEATURES_ENABLED:

            def get_game_match(slug: str) -> Game | None:
                # First look for an exact match
                games = games_db.get_games_by_slug(slug)
                if not games:
                    # Then look for matches
                    games = games_db.get_games(searches={"slug": slug})
                if len(games) > 1:
                    self._print(
                        command_line,
                        "Multiple games matching %s: %s" % (slug, ",".join(game["slug"] for game in games)),
                    )
                    return None
                if not games:
                    self._print(command_line, "No matching game for %s" % slug)
                    return None
                return Game(games[0]["id"])

            if option := options.lookup_value("save-stats"):
                game = get_game_match(option.get_string())
                if game:
                    show_save_stats(game, output_format="json" if options.contains("json") else "text")
                return 0
            if option := options.lookup_value("save-upload"):
                game = get_game_match(option.get_string())
                if game:
                    upload_save(game)
                return 0
            if option := options.lookup_value("save-check"):
                game = get_game_match(option.get_string())
                if game:
                    save_check(game)
                return 0

        # Execute command in Lutris context
        if option := options.lookup_value("exec"):
            command = option.get_string()
            return self.execute_command(command)

        if options.contains("submit-issue"):
            IssueReportWindow(application=self).present()
            return 0

        url = options.lookup_value(GLib.OPTION_REMAINING)
        try:
            installer_info = self.get_lutris_action(url)
        except ValueError:
            self._print(command_line, _("%s is not a valid URI") % (url.get_strv() if url else "''"))
            return 1

        game_slug = installer_info["game_slug"]
        action = installer_info["action"]
        service = installer_info["service"]
        appid = installer_info["appid"]
        launch_config_name = installer_info["launch_config_name"]

        if launch_config_var := options.lookup_value("launch-config-name"):
            launch_config_name = launch_config_var.get_string()

        append_args_var = options.lookup_value("launch-args-append")
        launch_append_args = append_args_var.get_strv() if append_args_var else []

        revision = installer_info["revision"]

        installer_file = None
        if option := options.lookup_value("install"):
            installer_file = option.get_string()
            if installer_file.startswith(("http:", "https:")):
                try:
                    request = Request(installer_file).get()
                except HTTPError:
                    self._print(command_line, _("Failed to download %s") % installer_file)
                    return 1
                try:
                    headers = dict(request.response_headers or {})
                    file_name = headers["Content-Disposition"].split("=", 1)[-1]
                except (KeyError, IndexError):
                    file_name = os.path.basename(installer_file)
                file_path = os.path.join(tempfile.gettempdir(), file_name)
                self._print(
                    command_line, _("download {url} to {file} started").format(url=installer_file, file=file_path)
                )
                with open(file_path, "wb") as dest_file:
                    dest_file.write(request.content)
                installer_file = file_path
                action = "install"
            else:
                # Use the invoking process's cwd for relative paths, not the running instance's
                if not os.path.isabs(installer_file):
                    cwd = command_line.get_cwd()
                    if cwd:
                        installer_file = os.path.join(cwd, installer_file)
                installer_file = os.path.abspath(installer_file)
                action = "install"

            if not os.path.isfile(installer_file):
                self._print(command_line, _("No such file: %s") % installer_file)
                return 1

        db_game = None
        if game_slug and not service:
            if action == "rungameid":
                # Force db_game to use game id
                if not self.has_tray_icon() and (not self.window or not self.window.is_visible()):
                    self.quit_on_game_exit = True
                db_game = games_db.get_game_by_field(game_slug, "id")
            elif action == "rungame":
                # Force db_game to use game slug
                if not self.has_tray_icon() and (not self.window or not self.window.is_visible()):
                    self.quit_on_game_exit = True
                db_game = games_db.get_game_by_field(game_slug, "slug")
            elif action == "install":
                # Installers can use game or installer slugs
                if not self.has_tray_icon() and (not self.window or not self.window.is_visible()):
                    self.quit_on_game_exit = True
                db_game = games_db.get_game_by_field(game_slug, "slug") or games_db.get_game_by_field(
                    game_slug, "installer_slug"
                )
            else:
                # Dazed and confused, try anything that might works
                db_game = (
                    games_db.get_game_by_field(game_slug, "id")
                    or games_db.get_game_by_field(game_slug, "slug")
                    or games_db.get_game_by_field(game_slug, "installer_slug")
                )

        # If reinstall flag is passed, force the action to install
        if options.contains("reinstall"):
            action = "install"

        # Graphical commands
        self.set_tray_icon()
        self.activate()

        if not action:
            if db_game and db_game["installed"]:
                # Game found but no action provided, ask what to do
                dlg = InstallOrPlayDialog(str(db_game["name"]))
                if not dlg.action:
                    action = "cancel"
                elif dlg.action == "play":
                    action = "rungame"
                elif dlg.action == "install":
                    action = "install"
            elif game_slug or installer_file or service:
                # No game found, default to install if a game_slug or
                # installer_file is provided
                action = "install"

        if service and appid:
            service_game = ServiceGameCollection.get_game(service, appid)
            if service_game:
                service = get_enabled_services()[service]()
                service.install(service_game)
                return 0

        if action == "cancel":
            if self.window and not self.window.is_visible():
                self.quit()
            return 0

        if action == "install":
            installers = get_installers(
                game_slug=game_slug,
                installer_file=installer_file,
                revision=revision,
            )
            if installers:
                self.show_installer_window(installers)
        elif action in ("rungame", "rungameid"):
            if not db_game or not db_game["id"]:
                logger.warning("No game found in library")
                if self.window and not self.window.is_visible():
                    self.quit()
                return 0

            def on_error(error: BaseException) -> None:
                logger.exception("Unable to launch game: %s", error)

            game = Game(str(db_game["id"]))
            game.game_error.register(on_error)
            game.launch(CommandLineUIDelegate(launch_config_name, launch_args_append=launch_append_args))

            if game.state == game.STATE_STOPPED and self.window and not self.window.is_visible():
                self.quit()

            if self.quit_on_game_exit:

                def game_stop_signal_handler(signum: int, _frame: types.FrameType | None) -> None:
                    logger.debug("signal handler called with signal: %d", signum)
                    game.stop()

                signal.signal(signal.SIGTERM, game_stop_signal_handler)
                signal.signal(signal.SIGINT, game_stop_signal_handler)
        elif self.window:
            self.window.present()
            self.start_runtime_updates()
            # If the Lutris GUI is started by itself, don't quit it when a game stops
            self.quit_on_game_exit = False
        return 0

    def on_settings_changed(self, setting_key: str, new_value: Any, section: str) -> bool:
        if section == "lutris":
            if setting_key == "preferred_theme":
                self.style_manager.preferred_theme = new_value
            elif setting_key == "show_tray_icon" and self.window:
                if self.window.get_visible():
                    self.set_tray_icon()
        return True  # stop signal propagation

    def on_game_start(self, game: Game) -> None:
        self._running_games.append(game)
        if self.window and settings.read_bool_setting("hide_client_on_game_start"):
            self.window.set_visible(False)  # Hide launcher window

    def on_game_stopped(self, game: Game) -> None:
        """Callback to quit Lutris is last game stops while the window is hidden."""
        running_game_ids = [g.id for g in self._running_games]
        if game.id in running_game_ids:
            logger.debug("Removing %s from running IDs", game.id)
            try:
                del self._running_games[running_game_ids.index(game.id)]
            except ValueError:
                pass
        elif running_game_ids:
            logger.warning("%s not in %s", game.id, running_game_ids)
        else:
            logger.debug("Game has already been removed from running IDs?")

        if self.window and settings.read_bool_setting("hide_client_on_game_start") and not self.quit_on_game_exit:
            self.window.present()  # Show launcher window
        else:
            self._quit_if_hidden_and_idle()

    def on_install_ended(self) -> None:
        self._quit_if_hidden_and_idle()

    def on_download_queue_completed(self, _widget: Gtk.Widget = None) -> None:
        self._quit_if_hidden_and_idle()

    def on_window_removed(self, _app: Gtk.Application, window: Gtk.Window) -> None:
        # GTK 4's gtk_window_destroy() only drops GTK's own reference; a reference cycle
        # through a child's signal handler bound to the window then keeps it alive.
        # Force dispose like GTK 3 did; Dialog.destroy() already does this itself.
        if not isinstance(window, Dialog):
            schedule_at_idle(window.run_dispose)

    def _quit_if_hidden_and_idle(self) -> None:
        """Quits Lutris if the window is not visible and there is no ongoing activity
        (running games or active downloads) keeping it alive."""
        if not self.window or not self.window.is_visible():
            if not self.has_running_games and not self.has_active_downloads:
                if self.quit_on_game_exit or not self.has_tray_icon():
                    self.quit()

    @property
    def has_active_downloads(self) -> bool:
        """True if the download queue has active operations."""
        if self.window:
            return not self.window.is_download_queue_empty
        return False

    @property
    def launch_ui_delegate(self) -> LaunchUIDelegate:
        """The delegate for launches that have no window of their own to use.
        This is the main window once it exists, whatever command line we got;
        choices made on the command line are passed to the launch they apply to
        instead. Before that, it provides no UI."""
        return self.window or LaunchUIDelegate()

    def get_running_games(self) -> list[Game]:
        # This method reflects games that have stopped even if the 'game-stopped' signal
        # has not been handled yet; that handler will still clean up the list though.
        return [g for g in self._running_games if g.state != g.STATE_STOPPED]

    @property
    def has_running_games(self) -> bool:
        return bool(self.get_running_games())

    def get_running_game_ids(self) -> list[str]:
        """Returns the ids of the games presently running."""
        return [game.id for game in self.get_running_games()]

    def is_game_running_by_id(self, game_id: str) -> bool:
        """True if the ID is the ID of a game that is running."""
        return bool(game_id and str(game_id) in self.get_running_game_ids())

    def get_game_by_id(self, game_id: str) -> Game:
        """Returns the game with the ID given; if it's running this is the running
        game instance, and if not it's a fresh copy off the database."""
        for game in self.get_running_games():
            if game.id == str(game_id):
                return game

        return Game(game_id)

    @staticmethod
    def get_lutris_action(url: GLib.Variant | None) -> "InstallerInfoDict | dict[str, None]":
        installer_info = {
            "game_slug": None,
            "revision": None,
            "action": None,
            "service": None,
            "appid": None,
            "launch_config_name": None,
        }

        if url:
            urls = url.get_strv()

            if urls:
                url_str = urls[0]
                installer_info = parse_installer_url(url_str)
        return installer_info

    def print_game_list(self, command_line: Gio.ApplicationCommandLine, game_list: list["DbGameDict"]) -> None:
        for game in game_list:
            self._print(
                command_line,
                "{:4} | {:<40} | {:<40} | {:<15} | {:<64}".format(
                    game["id"],
                    game["name"][:40],
                    game["slug"][:40],
                    game["runner"] or "-",
                    game["directory"] or "-",
                ),
            )

    def print_game_json(self, command_line: Gio.ApplicationCommandLine, game_list: list["DbGameDict"]) -> None:
        games = []
        games_categories_ids = categories_db.get_all_games_categories()
        all_categories = {c["id"]: c["name"] for c in categories_db.get_categories()}

        for game in game_list:
            playtime = timedelta(hours=game["playtime"]) if game["playtime"] else None
            cover_path = resources.get_cover_path(game["slug"]) if game["slug"] else None

            if cover_path and not os.path.exists(cover_path):
                cover_path = None

            category_ids = games_categories_ids.get(game["id"], [])
            categories = [all_categories[c_id] for c_id in category_ids if c_id in all_categories]

            game_obj = {
                "id": game["id"],
                "slug": game["slug"],
                "name": game["name"],
                "runner": game["runner"],
                "platform": game["platform"] or None,
                "year": game["year"] or None,
                "directory": game["directory"] or None,
                "playtime": str(playtime) if playtime else None,
                "playtimeSeconds": playtime.total_seconds() if playtime else None,
                "lastplayed": (str(datetime.fromtimestamp(game["lastplayed"])) if game["lastplayed"] else None),
                "coverPath": cover_path,
                "categories": categories,
            }

            games.append(game_obj)

        self._print(command_line, json.dumps(games, indent=2))

    def print_game_config_yaml(self, command_line: Gio.ApplicationCommandLine, game_config: dict[str, Any]) -> None:
        self._print(command_line, yaml.safe_dump(game_config, default_flow_style=False))

    def print_game_config_json(self, command_line: Gio.ApplicationCommandLine, game_config: dict[str, Any]) -> None:
        self._print(command_line, json.dumps(game_config, indent=2))

    def print_service_game_list(
        self, command_line: Gio.ApplicationCommandLine, game_list: list["DBServiceGame"]
    ) -> None:
        for game in game_list:
            self._print(
                command_line,
                "{:4} | {:<40} | {:<40} | {:<15} | {:<15}".format(
                    game["id"],
                    str(game["name"])[:40],
                    str(game["slug"])[:40],
                    str(game["service"])[:15],
                    "true" if game["installed"] else "false"[:15],
                ),
            )

    def print_service_game_json(
        self, command_line: Gio.ApplicationCommandLine, game_list: list["DBServiceGame"]
    ) -> None:
        games = [
            {
                "id": game["id"],
                "slug": game["slug"],
                "name": game["name"],
                "service": game["service"],
                "appid": game["appid"],
                "installed": game["installed"],
                "details": game["details"],
            }
            for game in game_list
        ]
        self._print(command_line, json.dumps(games, indent=2))

    def print_steam_list(self, command_line: Gio.ApplicationCommandLine) -> None:
        steamapps_paths = get_steamapps_dirs()
        for path in steamapps_paths if steamapps_paths else []:
            appmanifest_files = get_appmanifests(path)
            for appmanifest_file in appmanifest_files:
                appmanifest = AppManifest(os.path.join(path, appmanifest_file))
                self._print(
                    command_line,
                    " {:8} | {:<60} | {}".format(
                        appmanifest.steamid,
                        appmanifest.name or "-",
                        ", ".join(appmanifest.states),
                    ),
                )

    @staticmethod
    def execute_command(command: str) -> int:
        """Execute an arbitrary command in a Lutris context
        with the runtime enabled and monitored by a MonitoredCommand;
        returns its exit code, 128 + the signal number if it was killed,
        or 1 if it could not be run.
        """
        logger.info("Running command '%s'", command)
        monitored_command = exec_command(command)
        if not monitored_command.game_process:
            return 1

        loop = GLib.MainLoop()

        def on_stop() -> bool:
            loop.quit()
            return True

        # The child watch can't fire until the loop runs, so this can't miss the exit.
        monitored_command.stop_func = on_stop
        try:
            loop.run()
        except KeyboardInterrupt:
            monitored_command.stop()
        if not monitored_command.return_code:
            return 1  # the wrapper wrote no return code, so the command never ran
        return_code = int(monitored_command.return_code)
        if return_code < 0:  # killed by signal -return_code; exit with 128 + it, as a shell does
            return 128 - return_code
        return return_code

    def print_steam_folders(self, command_line: Gio.ApplicationCommandLine) -> None:
        steamapps_paths = get_steamapps_dirs()
        if steamapps_paths:
            for path in steamapps_paths:
                self._print(command_line, path)

    def print_runners(self) -> None:
        runner_names = get_runner_names()
        sorted_names = sorted(runner_names, key=lambda x: x.lower())
        for name in sorted_names:
            print(name)

    def print_wine_runners(self) -> None:
        runnersName = get_runners("wine")
        for i in runnersName["versions"]:
            if i["version"]:
                print(i)

    @staticmethod
    def parse_runner_name_and_version(runner_version_name: str):
        runner_name, _, version = runner_version_name.partition(":")
        return runner_name, version

    def install_runner(self, runner: str) -> None:
        self.install_cli(runner)

    def uninstall_runner(self, runner: str) -> None:
        self.uninstall_runner_cli(runner)

    def install_cli(self, runner_version_name: str) -> None:
        """
        install the runner provided in prepare_runner_cli()
        """
        runner_name, version = self.parse_runner_name_and_version(runner_version_name)
        install_kwargs = dict[str, Any]()
        version_str = ""
        if version:
            install_kwargs["version"] = version
            version_str = f" ({version})"
        try:
            runner = import_runner(runner_name)()
            if not runner.supports_version_install() and version:
                print(
                    _("Runner '%s' does not support version argument, please use '--install-runner %s' to install")
                    % (runner_name, runner_name)
                )
                return

            if runner.is_installed(suppress_allowed=False, fallback=False, **install_kwargs):
                print(_("'%s%s' is already installed.") % (runner_name, version_str))
            else:
                # libretro.install uses the "version" arg to pass in the core name
                runner.install(InstallUIDelegate(), callback=None, **install_kwargs)
                print(_("'%s%s' has been installed") % (runner_name, version_str))
        except (InvalidRunnerError, RunnerInstallationError) as ex:
            print(ex.message)

    def uninstall_runner_cli(self, runner_version_name: str) -> None:
        """
        uninstall the runner given in application file located in lutris/gui/application.py
        provided using lutris -u <runner>
        """
        runner_name, version = self.parse_runner_name_and_version(runner_version_name)
        install_kwargs = dict[str, Any]()
        version_str = ""
        if version:
            install_kwargs["version"] = version
            version_str = f" ({version})"

        try:
            runner_class = import_runner(runner_name)
            runner = runner_class()
        except InvalidRunnerError:
            logger.error("Failed to import Runner: %s", runner_name)
            return

        if not runner.supports_version_install() and version:
            print(
                _("Runner '%s' does not support version argument, please use '--uninstall-runner %s' to uninstall")
                % (runner_name, runner_name)
            )
            return
        if not runner.is_installed(suppress_allowed=False, fallback=False, **install_kwargs):
            print(_("Runner '%s%s' is not installed.") % (runner_name, version_str))
            return
        if not runner.can_uninstall():
            print(_("Runner '%s%s' cannot be uninstalled.") % (runner_name, version_str))
            return

        # General uninstall case
        if not runner.supports_version_install():
            try:
                runner.uninstall(lambda: print(_("'%s' has been uninstalled.") % (runner_name,)))
            except RuntimeError as ex:
                print(_("Failed to uninstall '%s%s' due to error: %s") % (runner_name, version_str, ex))
            return

        # libretro and wine uninstall case - Their uninstall methods accept a version parameter
        version = install_kwargs.get("version")
        if not version:
            prompt_string = _("Are you sure you want to delete %s and all of the installed runners/cores? [y/N] ") % (
                runner.name,
            )
            ans = input(prompt_string)
            if ans.lower() not in ("y", "yes"):
                print(_("Not removing %s") % (runner.name,))
                return
        try:
            runner.uninstall(
                lambda: print(_("'%s%s' has been uninstalled.") % (runner_name, version_str)), **install_kwargs
            )
        except DirectoryNotFoundError as dir_ex:
            print(
                _("Runner '%s%s' was not uninstalled due to missing directory: %s") % (runner_name, version_str, dir_ex)
            )
        except RuntimeError as ex:
            print(_("Failed to uninstall '%s%s' due to error: %s") % (runner_name, version_str, ex))

    def do_shutdown(self) -> None:  # pylint: disable=arguments-differ
        logger.info("Shutting down Lutris")
        if self.window:
            selected_category = "%s:%s" % self.window.selected_category
            settings.write_setting("selected_category", selected_category)
            self.window.destroy()
        try:
            sweep_installer_cache()
        except Exception as ex:
            logger.exception("Failed to clean up the installer cache: %s", ex)
        Gtk.Application.do_shutdown(self)

    def set_tray_icon(self) -> None:
        """Creates or destroys a tray icon for the application"""
        active = settings.read_setting("show_tray_icon", default="false").lower() == "true"
        if active and not self.tray:
            self.tray = LutrisStatusIcon(application=self)
        if self.tray:
            self.tray.set_visible(active)

    def has_tray_icon(self) -> bool:
        return bool(self.tray and self.tray.is_visible())
