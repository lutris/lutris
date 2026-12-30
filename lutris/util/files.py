import json
import os
from enum import Enum
from typing import Any

from lutris.util.system import get_md5_hash

# A file list describes the files of a folder by name, size and modification time. This is
# the one format for the files Lutris installs (games, runners) and for the user's files it
# keeps track of (saves, configuration...), so they can be compared with what is on disk or
# with a copy kept elsewhere.
FILE_NAME_KEY = "file"
FILE_SIZE_KEY = "size"
FILE_MODIFIED_KEY = "modified"
# A file list document has a section per type of files, each with its path and its files.
SECTION_PATH_KEY = "path"
SECTION_FILES_KEY = "files"
INSTALL_SECTION = "install"


class FileChange(Enum):
    """How a file on disk differs from a file list"""

    ADDED = "added"
    MODIFIED = "modified"
    REMOVED = "removed"


def get_file_list(path: str, excluded_names: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Return the files of a folder, with their name relative to it, their size and their
    modification time. 'path' can also be a single file. Files of the folder itself whose
    name is in 'excluded_names' are left out."""
    path = path.rstrip("/")
    if os.path.isfile(path):
        file_paths = {os.path.basename(path): path}
    else:
        file_paths = {}
        for root, _dirs, file_names in os.walk(path):
            for file_name in file_names:
                file_path = os.path.join(root, file_name)
                file_paths[os.path.relpath(file_path, path)] = file_path
    file_list = []
    for name in sorted(file_paths):
        if name in excluded_names:
            continue
        file_stats = os.lstat(file_paths[name])
        file_list.append(
            {FILE_NAME_KEY: name, FILE_SIZE_KEY: file_stats.st_size, FILE_MODIFIED_KEY: file_stats.st_mtime}
        )
    return file_list


def compare_file_lists(reference: list[dict[str, Any]], current: list[dict[str, Any]]) -> dict[FileChange, list[str]]:
    """Return the names of the files of 'current' that were added, modified (another size or
    modification time) or removed since 'reference' was made. A list can leave out the
    modification times, like the ones made where runners are built: they don't survive
    packaging. Files are then compared by size alone."""
    reference_files = {file_info[FILE_NAME_KEY]: file_info for file_info in reference}
    current_files = {file_info[FILE_NAME_KEY]: file_info for file_info in current}
    changes: dict[FileChange, list[str]] = {change: [] for change in FileChange}
    for name, file_info in current_files.items():
        if name not in reference_files:
            changes[FileChange.ADDED].append(name)
        elif any(
            file_info[key] != reference_files[name][key]
            for key in (FILE_SIZE_KEY, FILE_MODIFIED_KEY)
            if key in file_info and key in reference_files[name]
        ):
            changes[FileChange.MODIFIED].append(name)
    changes[FileChange.REMOVED] = [name for name in reference_files if name not in current_files]
    return changes


def write_file_list(file_list_path: str, section: str, path: str, excluded_names: tuple[str, ...] = ()) -> None:
    """Write the file list of a folder to a JSON document, as one of its sections."""
    document = {section: {SECTION_PATH_KEY: path, SECTION_FILES_KEY: get_file_list(path, excluded_names)}}
    with open(file_list_path, "w", encoding="utf-8") as file_list_file:
        json.dump(document, file_list_file, indent=2)


def read_file_list(file_list_path: str, section: str) -> list[dict[str, Any]] | None:
    """Return the file list of a section of a JSON document written by write_file_list(),
    or None if there isn't a usable one."""
    try:
        with open(file_list_path, encoding="utf-8") as file_list_file:
            file_list: list[dict[str, Any]] = json.load(file_list_file)[section][SECTION_FILES_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return file_list


def get_display_path(path):
    """Collapse the home directory prefix to ~ for display."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + "/"):
        return "~" + path[len(home) :]
    return path


def get_folder_contents(target_directory: str, with_hash: bool = True) -> list:
    """Recursively iterate over a folder content and return its details"""
    folder_content = []
    for path, dir_names, file_names in os.walk(target_directory):
        for dir_name in dir_names:
            dir_path = os.path.join(path, dir_name)
            folder_content.append(
                {
                    "name": dir_path,
                    "date_created": int(os.path.getctime(dir_path)),
                    "date_modified": int(os.path.getmtime(dir_path)),
                    "date_accessed": int(os.path.getatime(dir_path)),
                    "type": "folder",
                }
            )
        for file_name in file_names:
            file_path = os.path.join(path, file_name)
            file_stats = os.stat(file_path)
            file_desc = {
                "name": file_path,
                "size": file_stats.st_size,
                "date_created": int(file_stats.st_ctime),
                "date_modified": int(file_stats.st_mtime),
                "date_accessed": int(file_stats.st_atime),
                "type": "file",
            }
            if with_hash:
                file_desc["md5_hash"] = get_md5_hash(file_path)
            folder_content.append(file_desc)
    return folder_content
