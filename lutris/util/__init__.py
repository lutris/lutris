"""Misc common functions"""

import functools
from collections.abc import Callable, Mapping
from threading import Lock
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
        lock = Lock()
        loading = False
        reload_callbacks: list[Callable[[], None]] = []

        @functools.wraps(choices_func)
        def wrapper(*args: DecoratedParams.args, **kwargs: DecoratedParams.kwargs) -> DecoratedResult | list[Any]:
            nonlocal loading
            with lock:
                # The cache can start appearing on disk before the worker has
                # finished writing it. Wait for the worker's completion, and
                # do not start another generator for the same choices.
                if loading:
                    return []
                start_loading = not ready()
                if start_loading:
                    loading = True

            if not start_loading:
                return choices_func(*args, **kwargs)

            try:
                from lutris.util.jobs import AsyncCall

                AsyncCall(generate, _on_loaded)
            except Exception:
                with lock:
                    loading = False
                    reload_callbacks.clear()
                raise
            return []

        def register_reload_callback(callback: Callable[[], None]) -> None:
            # Widgets call this even when the choices were already available.
            # In that case there is no completion to release the callback.
            with lock:
                if loading:
                    reload_callbacks.append(callback)

        wrapper.register_reload_callback = register_reload_callback  # type: ignore[attr-defined]

        def _on_loaded(result: Any, error: Any) -> None:
            nonlocal loading
            from lutris.util.log import logger

            try:
                if error:
                    logger.exception("%s: %s", error_message, error)
                elif result and invalidate is not None:
                    invalidate()
            finally:
                # Release registrations on success or failure, before invoking
                # callbacks, to allow a callback to start a new load safely.
                with lock:
                    callbacks = reload_callbacks.copy()
                    reload_callbacks.clear()
                    loading = False
            if result and not error:
                for callback in callbacks:
                    callback()

        return wrapper

    return decorator
