"""Base class and utilities for JSON based runners"""

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lutris import settings
from lutris.runners.model import ModelRunner, can_create_runner
from lutris.util import datapath
from lutris.util.log import logger

if TYPE_CHECKING:
    from lutris.config import LutrisConfig

JSON_RUNNER_SYSTEM_DIR = Path(datapath.get()) / "json"
JSON_RUNNER_USER_DIR = Path(settings.RUNNER_DIR) / "json"

JSON_RUNNER_DIRS = [JSON_RUNNER_SYSTEM_DIR, JSON_RUNNER_USER_DIR]


class JsonRunner(ModelRunner):
    json_path: Path | None = None

    def __init__(self, config: "LutrisConfig | None" = None, *, use_cache=True, update_cache=True):
        if not self.json_path:
            raise RuntimeError("Create subclasses of JsonRunner with the json_path attribute set")

        super().__init__(config=config, use_cache=use_cache)
        spec = None
        if use_cache:
            spec = ModelRunner.get_cached_runner_spec(self.json_path)
        if spec is None:
            with open(self.json_path, encoding="utf-8") as json_file:
                json_data: dict[str, Any] = json.load(json_file)
                self.from_dict(json_data, update_cache=update_cache)

    @property
    def file_path(self):
        return self.json_path


def get_json_runner_path(runner_name: str) -> Path | None:
    """Return the path of the JSON definition of a runner, for runner classes built on one."""
    for json_dir in JSON_RUNNER_DIRS:
        json_path = json_dir / f"{runner_name}.json"
        if json_path.exists():
            return json_path
    return None


def load_json_runners_from_dir(json_dir: Path) -> dict[Any, Any]:
    if not json_dir.is_dir():
        return {}
    json_runners = {}
    for json_path in json_dir.iterdir():
        if json_path.suffix not in [".json"]:
            continue
        json_data = None
        try:
            with open(json_path, encoding="utf-8") as json_file:
                json_data = json.load(json_file)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as err:
            logger.warning("Failed to parse JSON runner file %s. Error: %s", str(json_path), str(err))
        # Continue if loaded data is not a dictionary or it is empty
        if not isinstance(json_data, dict) or not json_data:
            continue
        runner_name = json_data.get("name") or json_path.stem
        runner_class = type(runner_name, (JsonRunner,), {"json_path": json_path})
        if can_create_runner(runner_class, json_path):
            json_runners[runner_name] = runner_class
    return json_runners


def load_json_runners() -> dict[Any, Any]:
    json_runners = {}
    for json_dir in JSON_RUNNER_DIRS:
        json_runners |= load_json_runners_from_dir(json_dir)
    return json_runners
