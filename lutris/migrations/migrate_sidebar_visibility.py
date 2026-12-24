"""Migrate 'visible_in_side_panel' runner configs to 'suppressed'.

The 'visible_in_side_panel' runner option has been replaced by the runner
suppression feature, which hides runners from the sidebar, game config
dropdown, and saved search editor.

Only runners installed outside of Lutris can be suppressed, and many of them are
suppressed by default. For those, both directions of the old setting are carried over:
  visible_in_side_panel: false  →  suppressed: true
  visible_in_side_panel: true   →  suppressed: false  (override the new default)

For any other runner, including those Lutris installed itself, the old key is just removed."""

import os

from lutris import settings
from lutris.runners import InvalidRunnerError, import_runner
from lutris.util.log import logger
from lutris.util.yaml import read_yaml_from_file, write_yaml_to_file


def _can_suppress(runner_name: str) -> bool:
    try:
        runner = import_runner(runner_name)()
    except InvalidRunnerError:
        return False  # a runner Lutris no longer has; nothing to suppress
    return runner.can_suppress()


def migrate():
    runners_dir = settings.RUNNERS_CONFIG_DIR
    if not os.path.isdir(runners_dir):
        return

    for filename in os.listdir(runners_dir):
        if not filename.endswith(".yml"):
            continue
        config_path = os.path.join(runners_dir, filename)
        try:
            config = read_yaml_from_file(config_path)
            if not config:
                continue
            runner_name = filename[:-4]  # strip .yml
            runner_config = config.get(runner_name, {})
            if not runner_config:
                continue

            visible = runner_config.pop("visible_in_side_panel", None)
            if visible is None:
                continue

            if "suppressed" not in runner_config and _can_suppress(runner_name):
                runner_config["suppressed"] = not visible

            config[runner_name] = runner_config
            write_yaml_to_file(config, filepath=config_path)
        except Exception as ex:
            logger.exception("Failed to migrate visible_in_side_panel in '%s': %s", config_path, ex)
