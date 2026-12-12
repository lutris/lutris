"""Installer task for user Flatpak applications."""

import shutil
from gettext import gettext as _
from pathlib import Path

from lutris.installer.errors import ScriptingError
from lutris.monitored_command import MonitoredCommand
from lutris.runners.commands import register_runner_task
from lutris.util import flatpak
from lutris.util.flatpak_install import stage_bundle


class FlatpakInstallCommand(MonitoredCommand):
    def __init__(self, appid: str, file: str | None, remote: str, arch: str, branch: str):
        command = flatpak.get_command() + ["install", "--user", "--noninteractive"]
        if arch:
            command.append(f"--arch={arch}")
        staged_directory = ""
        if file:
            bundle = Path(file).expanduser().resolve()
            bundle, staged_directory = stage_bundle(bundle)
            command += ["--bundle", str(bundle)]
        else:
            command += [remote, appid]
            if branch:
                command.append(branch)
        super().__init__(command, title=_("Installing Flatpak application: %s") % appid)
        self.appid = appid
        self.staged_directory = staged_directory
        self.stop_func = self._cleanup

    def finish_installation(self, interpreter) -> None:
        from lutris.util.flatpak import get_installed_apps

        get_installed_apps.cache_clear()
        installer = interpreter.installer
        game = installer.script.get("game", {})
        if (
            self.return_code == "0"
            and installer.runner == "flatpak"
            and game.get("appid")
            and interpreter._substitute(game["appid"]) == self.appid
        ):
            game.setdefault("install_type", "user")

    def _cleanup(self) -> bool:
        if self.staged_directory:
            shutil.rmtree(self.staged_directory, ignore_errors=True)
        return True


@register_runner_task
def install_flatpak(
    appid: str,
    file: str | None = None,
    remote: str = "flathub",
    arch: str = "",
    branch: str = "",
) -> FlatpakInstallCommand:
    """Install an application from a remote or a downloaded .flatpak bundle."""
    if not appid:
        raise ScriptingError(_("The appid parameter is required for install_flatpak."))
    try:
        command = FlatpakInstallCommand(appid, file, remote, arch, branch)
        command.start()
        if command.game_process is None:
            command._cleanup()
            raise ScriptingError(_("Unable to start Flatpak installation."))
        return command
    except OSError as error:
        raise ScriptingError(str(error)) from error
