"""
Verifies the task registration system
Task that are registered can be queried successfully via import_task()
while task that aren't return a None instance
"""

from unittest import TestCase
from unittest.mock import patch

from lutris.runners import import_task
from lutris.runners.commands import InvalidRunnerCommandModuleError, register_runner_task
from lutris.util.test_config import setup_test_environment

setup_test_environment()


def _test_task_func():
    return None


class TestCommands(TestCase):
    def test_registered_task_are_found(self):
        RUNNER_TASK_DICT = {
            "wine": [
                "set_regedit",
                "set_regedit_file",
                "delete_registry_key",
                "create_prefix",
                "wineexec",
                "winekill",
                "winetricks",
                "winecfg",
                "eject_disc",
                "install_cab_component",
                "open_wine_terminal",
            ],
            "dosbox": ["dosexec", "makeconfig"],
            "flatpak": ["install_flatpak"],
        }
        for runner_name, task_list in RUNNER_TASK_DICT.items():
            for task in task_list:
                with self.subTest(
                    f"Test task is registered: {task} is registered for {runner_name}",
                    runner_name=runner_name,
                    task_name=task,
                ):
                    task_func = import_task(runner_name, task)
                    self.assertTrue(callable(task_func), f"Registered task '{task}' was not found")

    def test_non_existent_method_in_runner_returns_none(self):
        task_func = import_task("wine", "_____Does_Not_Exist___")
        self.assertIsNone(task_func)

    def test_non_existent_runner_returns_none(self):
        task_func = import_task("__not_a_real_runner", "func")
        self.assertIsNone(task_func)

    def test_valid_method_in_runner_that_is_not_registered_returns_none(self):
        task_func = import_task("wine", "is_disallowed_fs")
        self.assertIsNone(task_func)

    def test_registration_from_non_runner_command_module_raises(self):
        with self.assertRaises(InvalidRunnerCommandModuleError):
            register_runner_task(_test_task_func)

    def test_registered_task_imported_into_another_runner_returns_none(self):
        import lutris.runners.commands.wine as wine_commands
        from lutris.runners.commands.flatpak import install_flatpak

        with patch.object(wine_commands, "install_flatpak", install_flatpak, create=True):
            self.assertIsNone(import_task("wine", "install_flatpak"))
