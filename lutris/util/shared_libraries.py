"""Shared libraries that some games need and that neither the system nor the Steam
Linux Runtime provide. Each library is downloaded once into a store; the set of
libraries a game uses is a folder of symlinks into that store, which is added to
the library path of the game."""

import hashlib
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from lutris import settings
from lutris.api import RUNNER_ARCHITECTURES
from lutris.exceptions import LibraryDownloadError
from lutris.util import http, system
from lutris.util.linux import LINUX_SYSTEM
from lutris.util.log import logger
from lutris.util.strings import parse_version

LIBRARY_STORE_DIR = os.path.join(settings.LIBRARY_DIR, "store")
LIBRARY_SETS_DIR = os.path.join(settings.LIBRARY_DIR, "sets")
CHECKSUM_TYPE = "sha256"
SONAME_MARKER = ".so"
SONAME_PARAM = "soname"
ARCHITECTURE_PARAM = "architecture"
SONAME_SEPARATOR = ","
PARTIAL_DOWNLOAD_SUFFIX = ".part"
_ARCHITECTURE_SEPARATORS = re.compile(r"[\s,]+")


@dataclass(frozen=True)
class Library:
    """A shared library a game needs, for one architecture"""

    soname: str
    architecture: str

    def __str__(self) -> str:
        return f"{self.soname} ({self.architecture})"

    @property
    def store_path(self) -> str:
        """The folder holding the downloaded versions of the library"""
        return os.path.join(LIBRARY_STORE_DIR, self.architecture, self.soname)


def _is_file_name(name: Any) -> bool:
    """True if the name can't lead anywhere else than to a file of its parent folder"""
    return isinstance(name, str) and bool(name) and name == os.path.basename(name) and not name.startswith(".")


def parse_libraries(option_value: Any) -> list[Library]:
    """Return the libraries listed in the value of the 'libraries' option, which maps
    sonames to the architectures needed, like {"libpng12.so.0": "i386 x86_64"}. No
    architecture means the one of this machine. Invalid entries are logged and skipped."""
    if not option_value:
        return []
    if not isinstance(option_value, dict):
        logger.error("Invalid libraries option, a mapping is expected: %s", option_value)
        return []
    libraries = []
    for soname, architectures in option_value.items():
        if not _is_file_name(soname) or SONAME_MARKER not in soname:
            logger.error("Ignoring invalid library name '%s'", soname)
            continue
        architecture_names = [name for name in _ARCHITECTURE_SEPARATORS.split(str(architectures or "")) if name]
        if not architecture_names and LINUX_SYSTEM.arch:
            architecture_names = [LINUX_SYSTEM.arch]
        for architecture in architecture_names:
            if architecture not in RUNNER_ARCHITECTURES:
                logger.error("Ignoring unknown architecture '%s' for library %s", architecture, soname)
                continue
            library = Library(soname, architecture)
            if library not in libraries:
                libraries.append(library)
    return sorted(libraries, key=lambda lib: (RUNNER_ARCHITECTURES.index(lib.architecture), lib.soname))


def get_installed_library_path(library: Library) -> str | None:
    """Return the path of the library in the store, or None if it was never downloaded.
    When several versions are there, the most recent one is used."""
    if not os.path.isdir(library.store_path):
        return None
    versions = sorted(os.listdir(library.store_path), key=parse_version, reverse=True)
    for version in versions:
        path = os.path.join(library.store_path, version, library.soname)
        if os.path.isfile(path):
            return path
    return None


def fetch_library_info(libraries: Iterable[Library]) -> dict[Library, dict[str, str]]:
    """Ask the Lutris API where to download the libraries from; the result has no entry
    for the libraries the API doesn't know."""
    sonames_by_architecture: dict[str, list[str]] = {}
    for library in libraries:
        sonames_by_architecture.setdefault(library.architecture, []).append(library.soname)
    library_info: dict[Library, dict[str, str]] = {}
    for architecture, sonames in sonames_by_architecture.items():
        query = urlencode({SONAME_PARAM: SONAME_SEPARATOR.join(sonames), ARCHITECTURE_PARAM: architecture})
        url = f"{settings.LIBRARY_URL}?{query}"
        try:
            response = http.Request(url).get().json
        except (http.HTTPError, ValueError) as ex:
            logger.error("Could not get the list of libraries from %s: %s", url, ex)
            raise LibraryDownloadError([str(lib) for lib in libraries if lib.architecture == architecture]) from ex
        for info in response or []:
            library = Library(info.get("soname"), info.get("architecture"))
            # The most recent build of a library comes first
            if library.architecture == architecture and library.soname in sonames:
                library_info.setdefault(library, info)
    return library_info


def download_library(library: Library, info: dict[str, str]) -> str:
    """Download a library to the store and return its path. The file is only kept if
    it has the checksum the API announced."""
    version = info.get("version")
    if not _is_file_name(version):
        logger.error("Invalid version '%s' for library %s", version, library)
        raise LibraryDownloadError([str(library)])
    version_path = os.path.join(library.store_path, str(version))
    library_path = os.path.join(version_path, library.soname)
    partial_path = library_path + PARTIAL_DOWNLOAD_SUFFIX
    os.makedirs(version_path, exist_ok=True)
    logger.info("Downloading library %s %s from %s", library, version, info.get("url"))
    try:
        http.download_file(info.get("url") or "", partial_path, overwrite=True, raise_errors=True)
    except http.HTTPError as ex:
        raise LibraryDownloadError([str(library)]) from ex
    if not os.path.isfile(partial_path):
        logger.error("Library %s has no download URL", library)
        raise LibraryDownloadError([str(library)])
    checksum = system.get_file_checksum(partial_path, CHECKSUM_TYPE)
    if checksum != info.get(CHECKSUM_TYPE):
        os.remove(partial_path)
        logger.error("Library %s has checksum %s, expected %s", library, checksum, info.get(CHECKSUM_TYPE))
        raise LibraryDownloadError([str(library)])
    os.replace(partial_path, library_path)
    return library_path


def get_library_set_path(libraries: Iterable[Library]) -> str:
    """Return the folder holding the symlinks for a set of libraries; games that use
    the same libraries share it."""
    names = "\n".join(sorted(f"{library.architecture}/{library.soname}" for library in libraries))
    return os.path.join(LIBRARY_SETS_DIR, hashlib.new(CHECKSUM_TYPE, names.encode()).hexdigest())


def _link_library_set(library_paths: dict[Library, str]) -> None:
    """Make the folder of a set of libraries contain a symlink to each of them, per architecture."""
    set_path = get_library_set_path(library_paths)
    for library, library_path in library_paths.items():
        architecture_path = os.path.join(set_path, library.architecture)
        os.makedirs(architecture_path, exist_ok=True)
        link_path = os.path.join(architecture_path, library.soname)
        if os.path.islink(link_path) and os.readlink(link_path) == library_path:
            continue
        if os.path.lexists(link_path):
            os.remove(link_path)
        system.create_symlink(library_path, link_path)


def install_libraries(option_value: Any) -> None:
    """Download the libraries of the 'libraries' option that aren't in the store yet,
    and prepare the folder that gets added to the library path. Raises
    LibraryDownloadError if a library can't be obtained."""
    libraries = parse_libraries(option_value)
    if not libraries:
        return
    library_paths = {library: get_installed_library_path(library) for library in libraries}
    missing_libraries = [library for library, path in library_paths.items() if not path]
    if missing_libraries:
        library_info = fetch_library_info(missing_libraries)
        unknown_libraries = [library for library in missing_libraries if library not in library_info]
        if unknown_libraries:
            logger.error("Libraries not available from Lutris: %s", ", ".join(map(str, unknown_libraries)))
            raise LibraryDownloadError([str(library) for library in unknown_libraries])
        for library in missing_libraries:
            library_paths[library] = download_library(library, library_info[library])
    _link_library_set({library: path for library, path in library_paths.items() if path})
    logger.debug("Libraries ready in %s: %s", get_library_set_path(libraries), ", ".join(map(str, libraries)))


def get_library_paths(option_value: Any) -> list[str]:
    """Return the folders to add to the library path for the 'libraries' option, one
    per architecture. install_libraries() has to be called first to fill them."""
    libraries = parse_libraries(option_value)
    if not libraries:
        return []
    set_path = get_library_set_path(libraries)
    architectures = dict.fromkeys(library.architecture for library in libraries)
    paths = [os.path.join(set_path, architecture) for architecture in architectures]
    return [path for path in paths if os.path.isdir(path)]
