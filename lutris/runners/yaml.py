"""Base class and utilities for YAML based runners"""

from pathlib import Path
from typing import TYPE_CHECKING, Any

from yaml import YAMLError

from lutris import settings
from lutris.runners.model import ModelRunner, can_create_runner
from lutris.util import datapath
from lutris.util.log import logger
from lutris.util.yaml import read_yaml_from_file

if TYPE_CHECKING:
    from lutris.config import LutrisConfig

YAML_RUNNER_SYSTEM_DIR = Path(datapath.get()) / "yaml"
YAML_RUNNER_USER_DIR = Path(settings.RUNNER_DIR) / "yaml"

YAML_RUNNER_DIRS = [YAML_RUNNER_SYSTEM_DIR, YAML_RUNNER_USER_DIR]


class YamlRunner(ModelRunner):
    yaml_path: Path | None = None

    def __init__(self, config: "LutrisConfig | None" = None, *, use_cache=True, update_cache=True):
        if not self.yaml_path:
            raise RuntimeError("Create subclasses of YamlRunner with the yaml_path attribute set")

        super().__init__(config=config, use_cache=use_cache)
        spec = None
        if use_cache:
            spec = ModelRunner.get_cached_runner_spec(self.yaml_path)
        if spec is None:
            yaml_data: dict[str, Any] = read_yaml_from_file(str(self.yaml_path))
            self.from_dict(yaml_data, update_cache=update_cache)

    @property
    def file_path(self):
        return self.yaml_path


def load_yaml_runners_from_dir(yaml_dir: Path) -> dict[Any, Any]:
    if not yaml_dir.exists():
        return {}

    yaml_runners = {}
    for yaml_path in yaml_dir.iterdir():
        if yaml_path.suffix not in [".yml", ".yaml"]:
            continue
        try:
            yaml_data = read_yaml_from_file(str(yaml_path))
        except (YAMLError, OSError, UnicodeDecodeError) as err:
            logger.warning("Failed to parse YAML runner file %s. Error: %s", str(yaml_path), str(err))
            continue
        else:
            if not isinstance(yaml_data, dict) or not yaml_data:
                logger.warning("Failed to parse YAML runner file %s", yaml_path)
                continue
        runner_name = yaml_data.get("name") or yaml_path.stem
        runner_class = type(runner_name, (YamlRunner,), {"yaml_path": yaml_path})
        if can_create_runner(runner_class, yaml_path):
            yaml_runners[runner_name] = runner_class

    return yaml_runners


def load_yaml_runners() -> dict[Any, Any]:
    yaml_runners = {}
    for yaml_dir in YAML_RUNNER_DIRS:
        yaml_runners |= load_yaml_runners_from_dir(yaml_dir)
    return yaml_runners
