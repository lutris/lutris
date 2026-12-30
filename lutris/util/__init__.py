"""Misc common functions"""

import functools
from collections.abc import Callable, Mapping
from typing import Any, Generic, ParamSpec, TypeVar, cast

AnyCallable = Callable[..., Any]
DecoratedResult = TypeVar("DecoratedResult")
DecoratedParams = ParamSpec("DecoratedParams")


def selective_merge(base_obj: Any, delta_obj: Mapping[Any, Any]) -> Mapping[Any, Any]:
    """used by write_json"""
    if not isinstance(base_obj, dict):
        return delta_obj
    common_keys = set(base_obj).intersection(delta_obj)
    new_keys = set(delta_obj).difference(common_keys)
    for k in common_keys:
        base_obj[k] = selective_merge(base_obj[k], delta_obj[k])
    for k in new_keys:
        base_obj[k] = delta_obj[k]
    return base_obj


class cache_single(Generic[DecoratedParams, DecoratedResult]):
    """A simple replacement for lru_cache, with no LRU behavior. This caches
    a single result from a function that has no arguments at all. Exceptions
    are not cached; there's a 'clear_cache()' function on the wrapper like with
    lru_cache to explicitly clear the cache, and a 'refresh()' function to
    replace what it holds."""

    def __init__(self, function: Callable[DecoratedParams, DecoratedResult]):
        functools.update_wrapper(self, function)
        self.function = function
        self.is_cached = False
        self.cached_item = None

    def __call__(self, *args: DecoratedParams.args, **kwargs: DecoratedParams.kwargs) -> DecoratedResult:
        if args or kwargs:
            return self.function(*args, **kwargs)

        if not self.is_cached:
            self.cached_item = self._call_without_args()
            self.is_cached = True

        return cast(DecoratedResult, self.cached_item)

    def _call_without_args(self) -> DecoratedResult:
        # We only cache calls without arguments. mypy can't know the function accepts none,
        # since its arguments could all be optional, so we must trust the caller here.
        function = cast(Callable[[], DecoratedResult], self.function)
        return function()

    def cache_clear(self) -> None:
        self.is_cached = False
        self.cached_item = None

    def refresh(self) -> DecoratedResult:
        """Computes the result again and caches it in place of the previous one.
        Unlike cache_clear(), this leaves the previous result in place until the new one
        is ready, so a worker thread can refresh a slow function without any other
        thread having to compute it in the meantime."""
        try:
            item = self._call_without_args()
        except Exception:
            self.cache_clear()
            raise

        self.cached_item = item
        self.is_cached = True
        return item


def async_choices(
    generate: AnyCallable,
    ready: Callable[[], bool],
    invalidate: Callable[[], None] | None = None,
    error_message: str = "Failed to load choices",
) -> Callable[[Callable[DecoratedParams, DecoratedResult]], Callable[DecoratedParams, DecoratedResult | list[Any]]]:
    """Decorator that wraps a choices callable with async background loading support.

    When the decorated function is called and ready() returns False, starts an AsyncCall to run
    generate() on a worker thread and returns [] immediately. When the worker completes,
    register_reload_callback() callbacks are fired on the UI thread so comboboxes can repopulate
    in place. When ready() returns True, calls through to the original function normally.

    Adds to the decorated function:
    - register_reload_callback: used by widget_generator to register combobox refresh callbacks

    See widget_generator._generate_choice() for how register_reload_callback is used.
    """

    def decorator(
        choices_func: Callable[DecoratedParams, DecoratedResult],
    ) -> Callable[DecoratedParams, DecoratedResult | list[Any]]:
        @functools.wraps(choices_func)
        def wrapper(*args: DecoratedParams.args, **kwargs: DecoratedParams.kwargs) -> DecoratedResult | list[Any]:
            if not ready():
                from lutris.util.jobs import AsyncCall

                AsyncCall(generate, _on_loaded)
                return []
            return choices_func(*args, **kwargs)

        wrapper._reload_callbacks = []  # type: ignore[attr-defined]
        wrapper.register_reload_callback = (  # type: ignore[attr-defined]
            lambda callback: wrapper._reload_callbacks.append(callback)  # type: ignore[attr-defined]
        )

        def _on_loaded(result: Any, error: Any) -> None:
            from lutris.util.log import logger

            if error:
                logger.exception("%s: %s", error_message, error)
            elif result:
                if invalidate is not None:
                    invalidate()
                for callback in wrapper._reload_callbacks:  # type: ignore[attr-defined]
                    callback()
            wrapper._reload_callbacks.clear()  # type: ignore[attr-defined]

        return wrapper

    return decorator
