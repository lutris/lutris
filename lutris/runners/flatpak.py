import os
from collections.abc import Callable
from gettext import gettext as _

from lutris.exceptions import GameConfigError, MissingExecutableError, UnavailableRunnerError
from lutris.runners import NonInstallableRunnerError
from lutris.runners.commands.flatpak import install_flatpak as install_flatpak
from lutris.runners.runner import Runner
from lutris.util import flatpak as _flatpak
from lutris.util import system
from lutris.util.flatpak_install import uninstall_user
from lutris.util.log import logger
from lutris.util.strings import split_arguments


class flatpak(Runner):
    """
    Runner for Flatpak applications.
    """

    description = _("Runs Flatpak applications")
    platform_dict = Runner.to_platform_dict([_("Linux")])
    entry_point_option = "appid"
    human_name = _("Flatpak")
    supports_container_runtime = False
    runnable_alone = False
    system_options_override = [{"option": "disable_runtime", "default": True}]

    game_options = [
        {
            "option": "appid",
            "required": True,
            "type": "string",
            "label": _("Application ID"),
            "help": _("The application's unique three-part identifier (tld.domain.app)."),
        },
        {
            "option": "arch",
            "type": "string",
            "label": _("Architecture"),
            "help": _(
                "The architecture to run. See flatpak --supported-arches for architectures supported by the host."
            ),
            "advanced": True,
        },
        {"option": "branch", "type": "string", "label": _("Branch"), "help": _("The branch to use."), "advanced": True},
        {
            "option": "install_type",
            "type": "string",
            "label": _("Install type"),
            "help": _("Can be system or user."),
            "advanced": True,
        },
        {
            "option": "args",
            "type": "string",
            "label": _("Args"),
            "help": _("Arguments to be passed to the application."),
        },
        {
            "option": "fcommand",
            "type": "string",
            "label": _("Command"),
            "help": _("The command to run instead of the one listed in the application metadata."),
            "advanced": True,
        },
        {
            "option": "working_dir",
            "type": "directory",
            "label": _("Working directory"),
            "warn_if_non_writable_parent": True,
            "help": _("The directory to run the command in. Note that this must be a directory inside the sandbox."),
            "advanced": True,
        },
        {
            "option": "env_vars",
            "type": "string",
            "label": _("Environment variables"),
            "help": _(
                "Set an environment variable in the application. "
                "This overrides to the Context section from the application metadata."
            ),
            "advanced": True,
        },
    ]

    def check_installed(self, **kwargs) -> bool:
        return _flatpak.is_installed()

    def get_executable(self) -> str:
        exe = _flatpak.get_executable()
        if not exe or not system.path_exists(exe):
            raise MissingExecutableError(_("The Flatpak executable could not be found."))
        return exe

    def install(self, install_ui_delegate, version=None, callback=None):
        raise NonInstallableRunnerError(
            _(
                "Flatpak installation is not handled by Lutris.\n"
                "Install Flatpak with the package provided by your distribution."
            )
        )

    def can_install(self):
        return False

    def can_uninstall(self):
        return False

    def uninstall(self, uninstall_callback: Callable[[], None] | None = None) -> None:
        raise RuntimeError("Flatpak can't be uninstalled from Lutris")

    @property
    def game_path(self):
        # The directory saved by the installer contains external game data,
        # not the deployment managed by Flatpak.
        directory = self.game_data.get("directory")
        return os.path.abspath(os.path.expanduser(directory)) if directory else ""

    def remove_game_data(self, app_id: str | None = None, game_path: str | None = None) -> None:
        if game_path and _flatpak.is_flatpak_owned_path(game_path):
            logger.warning("Not deleting %s; it belongs to Flatpak, not to Lutris", game_path)
            return
        super().remove_game_data(app_id=app_id, game_path=game_path)

    def uninstall_app(self):
        """Uninstall the user-scoped application without touching its game data."""
        if self.game_config.get("install_type") != "user":
            raise GameConfigError(_("Only user Flatpak applications can be uninstalled from Lutris."))
        try:
            uninstall_user(
                self.game_config.get("appid", ""),
                self.game_config.get("arch", ""),
                self.game_config.get("branch", ""),
            )
        except (OSError, RuntimeError, UnavailableRunnerError) as error:
            raise GameConfigError(str(error)) from error

    def get_command(self):
        arch = self.game_config.get("arch", "")
        branch = self.game_config.get("branch", "")
        fcommand = self.game_config.get("fcommand", "")
        command = _flatpak.get_bare_run_command(arch, fcommand, branch, self.game_config.get("install_type"))
        directory = self.game_path
        working_dir = self.game_config.get("working_dir", "")
        if working_dir:
            working_dir = os.path.expanduser(working_dir)
        if directory:
            if directory == "/" or ":" in directory:
                raise GameConfigError(_("Flatpak game directories must not be '/' or contain ':'."))
            command.append(f"--filesystem={directory}:rw")
        if working_dir:
            command.append(f"--cwd={working_dir}")
        return command

    def play(self):
        appid = self.game_config.get("appid", "")
        args = self.game_config.get("args", "")

        if not appid:
            raise GameConfigError(_("No application specified."))

        if appid.count(".") < 2:
            raise GameConfigError(
                _("Application ID is not specified in correct format.Must be something like: tld.domain.app")
            )

        if any(x in appid for x in ("--", "/")):
            raise GameConfigError(_("Application ID field must not contain options or arguments."))

        command = self.get_command() + [appid]
        if args:
            command.extend(split_arguments(args))
        return {"command": command}
