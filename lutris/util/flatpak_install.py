"""Helpers for installing downloaded Flatpak bundles from Lutris."""

import os
import shutil
import tempfile
from pathlib import Path

from lutris.util import flatpak


def stage_bundle(path: Path) -> tuple[Path, str]:
    """Copy a bundle to the shared app cache when Lutris runs sandboxed.

    flatpak-spawn --host cannot read Lutris' private sandbox temporary paths.
    ~/.var/app/<app-id>/cache is exposed at the same path on the host.
    """
    if not flatpak.is_sandboxed():
        return path, ""
    app_id = os.environ.get("FLATPAK_ID", "")
    if not app_id:
        raise OSError("Unable to determine the Lutris Flatpak application ID")
    cache = Path.home() / ".var/app" / app_id / "cache/lutris/flatpak-install"
    cache.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="bundle-", dir=cache))
    target = directory / path.name
    try:
        shutil.copyfile(path, target)
    except OSError:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return target, str(directory)


def uninstall_user(appid: str, arch: str = "", branch: str = "") -> None:
    """Uninstall a user application, keeping Flatpak's own diagnostic text."""
    import subprocess

    ref = f"{appid}/{arch or ''}/{branch}" if branch else appid
    command = flatpak.get_command() + ["uninstall", "--user", "--noninteractive"]
    if arch and not branch:
        command.append(f"--arch={arch}")
    command.extend(["--", ref])
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    flatpak.get_installed_apps.cache_clear()
