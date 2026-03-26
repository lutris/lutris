from collections.abc import Callable
from gettext import gettext as _
from typing import TYPE_CHECKING, cast

from gi.repository import Gdk, Gtk

from lutris.exceptions import UnavailableRunnerError
from lutris.game import Game
from lutris.gui import dialogs
from lutris.gui.dialogs.download import DownloadDialog
from lutris.services import SERVICES
from lutris.util.downloader import BaseDownloader, SimpleDownloader

if TYPE_CHECKING:
    from lutris.config import LaunchConfigDict
    from lutris.gui.lutriswindow import LutrisWindow
    from lutris.services.base import BaseService


class Delegate:
    def get_service(self, service_id: str) -> "BaseService":
        """Returns a new service object by its id. This seems dumb, but it is a work-around
        for Python's circular import limitations."""
        return SERVICES[service_id]()


class LaunchUIDelegate(Delegate):
    """These objects provide UI for the game while it is being launched;
    one provided to the launch() method.

    The default implementation provides no UI and makes default choices for
    the user, but DialogLaunchUIDelegate implements this to show dialogs and ask the
    user questions. Windows then inherit from DialogLaunchUIDelegate.

    If these methods throw any errors are reported via tha game-error signal;
    that is not part of this delegate because errors can be report outside of
    the launch() method, where no delegate is available.
    """

    def check_game_launchable(self, game: Game) -> bool:
        """See if the game can be launched. If there are adverse conditions,
        this can warn the user and ask whether to launch. If this returs
        False, the launch is cancelled. The default is to return True with no
        actual checks.
        """
        if not game.runner.is_installed(suppress_allowed=False):
            raise UnavailableRunnerError(_("The required runner '%s' is not installed.") % game.runner.name)
        return True

    def select_game_launch_config(self, game: Game) -> "LaunchConfigDict | None":
        """Prompt the user for which launch config to use. Returns None
        if the user cancelled, an empty dict for the primary game configuration
        and the launch_config as a dict if one is selected.

        The default is the select the primary game.
        """
        return {}  # primary game

    def wait_for_component_updates(self, game: Game, on_ready: Callable[[], None]) -> None:
        """Defer the launch until any in-progress Lutris component downloads
        complete. Launching while runtime/wine components are being installed
        can crash games or corrupt their Wine prefix (see issue #6702).

        The default invokes on_ready() immediately; DialogLaunchUIDelegate
        overrides this to show a wait dialog with a 'Launch Anyway' override.
        If the user cancels, on_ready is never called.
        """
        on_ready()

    def get_extra_game_launch_prepend_args(self) -> list[str]:
        """Specifies additional arguments to prepend to the argument list
        for the game launch command"""
        return []

    def get_extra_game_launch_append_args(self) -> list[str]:
        """Specifies additional arguments to append to the argument list
        for the game launch command"""
        return []


class InstallUIDelegate(Delegate):
    """These objects provide UI for a runner as it is installing itself.
    One of these must be provided to the install() method.

    The default implementation provides no UI and makes default choices for
    the user, but DialogInstallUIDelegate implements this to show dialogs and
    ask the user questions. Windows then inherit from DialogLaunchUIDelegate.
    """

    def show_install_yesno_inquiry(self, question: str, title: str) -> bool:
        """Called to ask the user a yes/no question.

        The default is 'yes'."""
        return True

    def show_install_file_inquiry(self, question: str, title: str, message: str) -> str | None:
        """Called to ask the user for a file.

        Lutris first asks the user the question given (showing the title);
        if the user answers 'Yes', it asks for the file using the message.

        Returns None if the user answers 'No' or cancels out. Returns the
        file path if the user selected one.

        The default is to return None always.
        """
        return None

    def download_install_file(self, url: str, destination: str) -> bool:
        """Downloads a file from a URL to a destination, overwriting any
        file at that path.

        Returns True if sucessful, and False if the user cancels.

        The default is to download with no UI, and no option to cancel.
        """
        downloader = SimpleDownloader(url, destination, overwrite=True)
        downloader.start()
        return downloader.join()


class CommandLineUIDelegate(LaunchUIDelegate):
    """This delegate can provide user selections that were provided on the command line."""

    def __init__(
        self,
        launch_config_name: str | None,
        launch_args_prepend: list[str] | None = None,
        launch_args_append: list[str] | None = None,
    ) -> None:
        self.launch_config_name = launch_config_name
        self.launch_args_extra_prepend = launch_args_prepend[:] if launch_args_prepend else []
        self.launch_args_extra_append = launch_args_append[:] if launch_args_append else []

    def select_game_launch_config(self, game: Game) -> "LaunchConfigDict | None":
        if not self.launch_config_name:
            return {}

        game_config = game.config.game_level.get("game", {}) if game.config else {}
        configs: list["LaunchConfigDict"] = game_config.get("launch_configs") or []

        for config in configs:
            if config.get("name") == self.launch_config_name:
                return config

        raise RuntimeError("The launch configuration '%s' could not be found." % self.launch_config_name)

    def get_extra_game_launch_prepend_args(self) -> list[str]:
        return self.launch_args_extra_prepend

    def get_extra_game_launch_append_args(self) -> list[str]:
        return self.launch_args_extra_append


class DialogInstallUIDelegate(InstallUIDelegate):
    """This provides UI for runner installation via dialogs."""

    def show_install_yesno_inquiry(self, question: str, title: str) -> bool:
        dialog = dialogs.QuestionDialog(
            {
                "parent": self,
                "question": question,
                "title": title,
            }
        )
        return Gtk.ResponseType.YES == dialog.result

    def show_install_file_inquiry(self, question: str, title: str, message: str) -> str | None:
        dlg = dialogs.QuestionDialog(
            {
                "parent": self,
                "question": question,
                "title": title,
            }
        )
        if dlg.result == dlg.YES:
            file_dlg = dialogs.FileDialog(message)
            return file_dlg.filename
        return None

    def download_install_file(self, url: str, destination: str) -> bool:
        dialog = DownloadDialog(url, destination, parent=self)
        dialog.run()
        return dialog.downloader.state == BaseDownloader.COMPLETED


class DialogLaunchUIDelegate(LaunchUIDelegate):
    """This provides UI for game launch via dialogs."""

    def check_game_launchable(self, game: Game) -> bool:
        if not game.runner.is_installed(suppress_allowed=False):
            installed = game.runner.install_dialog(cast(InstallUIDelegate, self))
            if not installed:
                return False

        return True

    def wait_for_component_updates(self, game: Game, on_ready: Callable[[], None]) -> None:
        from lutris.gui.lutriswindow import LutrisWindow  # noqa: PLC0415

        window = cast(LutrisWindow, self)
        if window.is_download_queue_empty:
            on_ready()
            return

        dialog = dialogs.ComponentUpdateWaitDialog(
            is_queue_empty=lambda: window.is_download_queue_empty,
            parent=window,
        )

        def on_response(_dialog, response):
            if response == Gtk.ResponseType.OK:
                on_ready()

        dialog.connect("response", on_response)
        dialog.present()

    def select_game_launch_config(self, game: Game) -> "LaunchConfigDict | None":
        config = game.config

        if not config:
            return {}  # use primary configuration

        game_config = config.game_level.get("game", {})
        configs: list["LaunchConfigDict"] = game_config.get("launch_configs")

        if not configs:
            return {}  # use primary configuration

        def get_preferred_config_index() -> int | None:
            # Validate that the settings are still valid; we need the index to
            # cope when two configs have the same name but we insist on a name
            # match. Returns None if it can't find a match, and then the user
            # must decide.
            preferred_name = game_config.get("preferred_launch_config_name")
            preferred_index: int = game_config.get("preferred_launch_config_index")

            if preferred_index == 0 or preferred_name == Game.PRIMARY_LAUNCH_CONFIG_NAME:
                return 0

            if preferred_name:
                if preferred_index:
                    try:
                        if configs[preferred_index - 1].get("name") == preferred_name:
                            return preferred_index
                    except IndexError:
                        pass

                for index, config in enumerate(configs):
                    if config.get("name") == preferred_name:
                        return index + 1

            return None

        def save_preferred_config(index: int) -> None:
            name = configs[index - 1].get("name") if index > 0 else Game.PRIMARY_LAUNCH_CONFIG_NAME
            game_config["preferred_launch_config_index"] = index
            game_config["preferred_launch_config_name"] = name
            config.save()

        def reset_preferred_config() -> None:
            game_config.pop("preferred_launch_config_index", None)
            game_config.pop("preferred_launch_config_name", None)
            config.save()

        # GTK 4 removed Gdk.Keymap; query the seat's keyboard for its
        # most-recent modifier state instead. Reflects whatever modifiers
        # were held at the last input event, which for a click on Play is
        # the click itself — so holding Shift while clicking still forces
        # the launch-config picker.
        if _shift_held():
            config_index = None
        else:
            config_index = get_preferred_config_index()

        if config_index is None:
            dlg = dialogs.LaunchConfigSelectDialog(
                game, configs, title=_("Select game to launch"), parent=cast("LutrisWindow", self)
            )
            if not dlg.confirmed:
                return None  # no error here- the user cancelled out

            config_index = dlg.config_index
            if dlg.dont_show_again:
                save_preferred_config(config_index)
            else:
                reset_preferred_config()

        return configs[config_index - 1] if config_index > 0 else {}


def _shift_held() -> bool:
    """Best-effort check for "is Shift currently held?" via the default
    seat's keyboard, which carries the modifier state from its most recent
    event. There is no API in GTK 4 that queries live modifier state
    outside an active event, so this is the GTK 3 Gdk.Keymap shim."""
    display = Gdk.Display.get_default()
    if not display:
        return False
    seat = display.get_default_seat()
    if not seat:
        return False
    keyboard = seat.get_keyboard()
    if not keyboard:
        return False
    return bool(keyboard.get_modifier_state() & Gdk.ModifierType.SHIFT_MASK)
