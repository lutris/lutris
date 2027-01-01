import gc
import threading
import unittest
import weakref
from unittest.mock import patch

from gi.repository import GLib

from lutris.util import async_choices, cache_single
from lutris.util.jobs import AsyncCall


class TestCacheSingle(unittest.TestCase):
    def test_no_args(self):
        call_count = 0

        @cache_single
        def no_args():
            nonlocal call_count
            call_count += 1
            return call_count

        self.assertEqual(no_args(), 1)
        self.assertEqual(no_args(), 1)

        no_args.cache_clear()
        self.assertEqual(no_args(), 2)
        self.assertEqual(no_args(), 2)

    def test_refresh_replaces_the_cached_result(self):
        call_count = 0

        @cache_single
        def no_args():
            nonlocal call_count
            call_count += 1
            return call_count

        self.assertEqual(no_args(), 1)
        self.assertEqual(no_args.refresh(), 2)
        self.assertEqual(no_args(), 2)

    def test_refresh_keeps_the_previous_result_until_done(self):
        seen_during_refresh = []

        @cache_single
        def no_args():
            if no_args.is_cached:
                seen_during_refresh.append(no_args())
            return len(seen_during_refresh)

        self.assertEqual(no_args(), 0)
        self.assertEqual(no_args.refresh(), 1)
        self.assertEqual(seen_during_refresh, [0])

    def test_refresh_does_not_cache_exceptions(self):
        should_fail = False

        @cache_single
        def no_args():
            if should_fail:
                raise ValueError("failed")
            return "ok"

        self.assertEqual(no_args(), "ok")
        should_fail = True
        with self.assertRaises(ValueError):
            no_args.refresh()
        self.assertFalse(no_args.is_cached)

    def test_with_args(self):
        @cache_single
        def with_args(return_value):
            return return_value

        self.assertEqual(with_args(1), 1)
        self.assertEqual(with_args(2), 2)

        with_args.cache_clear()
        self.assertEqual(with_args(3), 3)


class TestAsyncChoices(unittest.TestCase):
    def record_workers(self):
        workers = []

        def start_worker(*args, **kwargs):
            worker = AsyncCall(*args, **kwargs)
            workers.append(worker)
            return worker

        patcher = patch("lutris.util.jobs.AsyncCall", side_effect=start_worker)
        patcher.start()
        self.addCleanup(patcher.stop)
        return workers

    def finish_workers(self, workers):
        for worker in workers:
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive(), "Choice generation did not finish")
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def test_ready_choices_do_not_keep_a_closed_dialog_alive(self):
        @async_choices(generate=lambda: True, ready=lambda: True)
        def choices():
            return [("label", "value")]

        class Dialog:
            def reload(self):
                pass

        receiver = Dialog()
        reference = weakref.ref(receiver)
        self.assertEqual(choices(), [("label", "value")])
        choices.register_reload_callback(receiver.reload)
        del receiver
        gc.collect()
        self.assertIsNone(reference())

    def test_completion_runs_on_the_ui_thread_and_start_failure_is_retryable(self):
        ui_thread = threading.get_ident()
        worker_threads = []
        callback_threads = []
        ready = threading.Event()

        def generate():
            worker_threads.append(threading.get_ident())
            ready.set()
            return True

        @async_choices(generate, ready.is_set)
        def choices():
            return [("label", "value")]

        with patch("lutris.util.jobs.AsyncCall", side_effect=RuntimeError("cannot start thread")):
            with self.assertRaises(RuntimeError):
                choices()

        workers = self.record_workers()
        self.assertEqual(choices(), [])
        choices.register_reload_callback(lambda: callback_threads.append(threading.get_ident()))
        self.finish_workers(workers)
        self.assertEqual(len(workers), 1)
        self.assertEqual(len(worker_threads), 1)
        self.assertNotEqual(worker_threads[0], ui_thread)
        self.assertEqual(callback_threads, [ui_thread])
        self.assertEqual(choices(), [("label", "value")])

    def test_multiple_calls_coalesce_and_notify_each_waiter(self):
        workers = self.record_workers()
        started = threading.Event()
        allowed_to_finish = threading.Event()
        ready = threading.Event()
        invalidations = []
        notifications = []

        def generate():
            started.set()
            allowed_to_finish.wait(5)
            ready.set()
            return True

        @async_choices(generate, ready.is_set, invalidate=lambda: invalidations.append(True))
        def choices():
            return [("label", "value")]

        try:
            self.assertEqual(choices(), [])
            self.assertTrue(started.wait(5))
            choices.register_reload_callback(lambda: notifications.append("first"))
            self.assertEqual(choices(), [])
            choices.register_reload_callback(lambda: notifications.append("second"))
        finally:
            allowed_to_finish.set()
            self.finish_workers(workers)

        self.assertEqual(len(workers), 1)
        self.assertEqual(invalidations, [True])
        self.assertEqual(notifications, ["first", "second"])
        self.assertEqual(choices(), [("label", "value")])

    def test_cache_that_appears_while_loading_is_not_read_early(self):
        workers = self.record_workers()
        ready = threading.Event()
        allowed_to_finish = threading.Event()

        def generate():
            # For a downloaded archive, a directory can exist before extraction
            # has finished. Don't read it while the generator is in flight.
            ready.set()
            allowed_to_finish.wait(5)
            return True

        @async_choices(generate, ready.is_set)
        def choices():
            return [("label", "value")]

        try:
            self.assertEqual(choices(), [])
            self.assertTrue(ready.wait(5))
            self.assertEqual(choices(), [])
        finally:
            allowed_to_finish.set()
            self.finish_workers(workers)
        self.assertEqual(choices(), [("label", "value")])

    def test_failed_generation_does_not_retain_callbacks_and_can_retry(self):
        workers = self.record_workers()
        results = iter([False, True])
        ready = threading.Event()
        notifications = []

        def generate():
            result = next(results)
            if result:
                ready.set()
            return result

        @async_choices(generate, ready.is_set)
        def choices():
            return [("label", "value")]

        self.assertEqual(choices(), [])
        choices.register_reload_callback(lambda: notifications.append("failed"))
        self.finish_workers(workers)
        self.assertEqual(notifications, [])

        self.assertEqual(choices(), [])
        choices.register_reload_callback(lambda: notifications.append("successful"))
        self.finish_workers(workers)
        self.assertEqual(notifications, ["successful"])
        self.assertEqual(len(workers), 2)
        self.assertEqual(choices(), [("label", "value")])
