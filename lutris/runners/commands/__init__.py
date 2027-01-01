"""
Exposes registry for task commands
"""

from typing import Any, Callable, TypeAlias, TypeVar

from lutris.exceptions import LutrisError

RegisteredRunnerTaskDict: TypeAlias = dict[str, Callable[..., Any]]
REGISTERED_TASK: RegisteredRunnerTaskDict = {}

TaskFunction = TypeVar("TaskFunction", bound=Callable[..., Any])


class InvalidRunnerCommandModuleError(LutrisError):
    """Raised if the function is not imported from a
    `lutris.runners.commands.*` module"""


def register_runner_task(func: TaskFunction) -> TaskFunction:
    """
    Registers a task function associated with a runner to the Registered runner task dict
    The functions must reside inside a module that can be imported as
    `lutris.runners.commands.*`.
    For example, functions from `lutris.runners.commands.wine` can be registered.

    A counter example is that functions from `lutris.runners.wine` can NOT be registered.
    In that case the lookup of the task would fail in the `get_runner_command_module()`
    as that only imports runner command modules of the form `lutris.runners.commands.*`

    :raises InvalidRunnerCommandModuleError: Occurs if the function does not reside
        within a `lutris.runners.commands.*` module
    """
    if not func.__module__.startswith("lutris.runners.commands."):
        raise InvalidRunnerCommandModuleError(
            'Function "%s" was not imported from a "%s" module. The function resides in module "%s".'
            % (func.__name__, "lutris.runners.commands.*", func.__module__)
        )
    REGISTERED_TASK[f"{func.__module__}.{func.__name__}"] = func
    return func
