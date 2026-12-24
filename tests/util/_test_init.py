import unittest

from lutris.util import cache_single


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
