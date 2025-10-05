"""Base class and utilities for JSON based runners"""

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lutris import settings
from lutris.runners.model import ModelRunner
from lutris.util import datapath
from lutris.util.log import logger

if TYPE_CHECKING:
    from lutris.config import LutrisConfig

SETTING_JSON_RUNNER_DIR = Path(settings.RUNNER_DIR) / "json"

JSON_RUNNER_DIRS = [
    Path(datapath.get()) / "json",
    SETTING_JSON_RUNNER_DIR,
]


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


def load_json_runners():
    json_runners = {}
    for json_dir in JSON_RUNNER_DIRS:
        if not json_dir.is_dir():
            continue
        for json_path in json_dir.iterdir():
            if json_path.suffix not in [".json"]:
                continue
            json_data = {}
            try:
                with open(json_path, encoding="utf-8") as json_file:
                    json_data = json.load(json_file)
            except (json.JSONDecodeError, OSError) as err:
                logger.warning("Failed to parse JSON runner file %s. Error: %s", str(json_path), str(err))
            # Continue if json dict is empty
            if not json_data:
                continue
            runner_name = json_data.get("name") or json_path.stem
            runner_class = type(runner_name, (JsonRunner,), {"json_path": json_dir / json_path})
            json_runners[runner_name] = runner_class
    return json_runners
