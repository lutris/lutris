"""Tests for SimpleDownloader's handling of the streaming response."""

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import requests

from lutris.util.downloader import SimpleDownloader


class FakeResponse:
    """Minimal stand-in for a streaming requests.Response."""

    def __init__(self, chunks, raise_after=None):
        self.chunks = chunks
        self.raise_after = raise_after
        self.status_code = 200
        self.headers = {"Content-Length": str(sum(len(chunk) for chunk in chunks))}
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.close()

    def close(self):
        self.closed = True

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=None):  # noqa: ARG002
        for index, chunk in enumerate(self.chunks):
            if self.raise_after is not None and index == self.raise_after:
                raise OSError("connection reset")
            yield chunk


class TestResponseIsClosed(TestCase):
    """An abandoned stream holds its connection out of the pool, so the response
    has to be closed on every exit path, not just on a completed download."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.dest = str(Path(self.tmp_dir.name) / "dest.bin")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _run(self, response, stop_request=None):
        downloader = SimpleDownloader("https://example.com/game.bin", self.dest, overwrite=True)
        downloader._prepare_destination()
        downloader.stop_request = stop_request
        with patch("lutris.util.downloader.requests.get", return_value=response):
            try:
                downloader._do_download()
            except OSError:
                pass
        return downloader

    def test_closed_after_a_completed_download(self):
        response = FakeResponse([b"a" * 10, b"b" * 10])

        self._run(response)

        assert response.closed

    def test_closed_when_cancelled_part_way(self):
        response = FakeResponse([b"a" * 10, b"b" * 10])
        stop_request = threading.Event()
        stop_request.set()

        self._run(response, stop_request=stop_request)

        assert response.closed

    def test_closed_when_the_stream_fails(self):
        response = FakeResponse([b"a" * 10, b"b" * 10], raise_after=1)

        self._run(response)

        assert response.closed


class TestNonStandardStatus(TestCase):
    """requests' raise_for_status() only raises for 400-599, but GitHub's CDN has
    answered release downloads with '618 jwt:expired' and an HTML body."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.dest = Path(self.tmp_dir.name) / "umu-launcher-zipapp.tar"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_status_618_fails_without_writing_the_body(self):
        response = requests.Response()
        response.status_code = 618
        response.raw = io.BytesIO(b"<title>618 jwt:expired</title>")
        downloader = SimpleDownloader("https://example.com/umu.tar", str(self.dest), overwrite=True)
        downloader._prepare_destination()

        with patch("lutris.util.downloader.requests.get", return_value=response):
            with self.assertRaises(requests.HTTPError):
                downloader._do_download()
        downloader._release_resources()

        self.assertEqual(self.dest.read_bytes(), b"")


class NoFileDownloader(SimpleDownloader):
    """A downloader that writes nothing, for testing its state machine."""

    def _prepare_destination(self):
        pass


class FailedFlush(io.BytesIO):
    def close(self):
        if not self.closed:
            super().close()
            raise OSError("flush failed")


class TestJoinWakesUp(TestCase):
    """join() waits on the progress event; every way a download ends must set it."""

    def make_downloader(self):
        return NoFileDownloader("https://example.com/game.zip", "/nonexistent/game.zip")

    def test_completion_waits_for_the_destination_to_close(self):
        downloader = self.make_downloader()
        downloader.state = downloader.DOWNLOADING
        downloader.full_size = downloader.downloaded_size = 100

        # Observe what join() would see while close() is still flushing the file.
        states = []
        with patch.object(downloader, "_release_resources", lambda: states.append(downloader.state)):
            downloader.on_download_completed()
        self.assertEqual(states, [downloader.DOWNLOADING])
        self.assertEqual(downloader.state, downloader.COMPLETED)

    def test_blocking_progress_waits_even_after_the_last_byte(self):
        downloader = self.make_downloader()
        downloader.state = downloader.DOWNLOADING
        downloader.full_size = downloader.downloaded_size = 100
        downloader.get_stats()

        with patch.object(downloader.progress_event, "wait", side_effect=downloader.on_download_completed):
            downloader.check_progress(blocking=True)
        self.assertEqual(downloader.state, downloader.COMPLETED)

    @contextmanager
    def waiting_at_full_progress(self):
        """The joiner has consumed the final chunk's event and is waiting for cleanup."""
        downloader = self.make_downloader()
        downloader.state = downloader.DOWNLOADING
        downloader.full_size = downloader.downloaded_size = 100
        downloader.get_stats()
        waiting = threading.Event()
        wait = downloader.progress_event.wait

        def signal_wait():
            waiting.set()
            return wait()

        with patch.object(downloader.progress_event, "wait", signal_wait), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(downloader.join)
            try:
                self.assertTrue(waiting.wait(timeout=2))
                yield downloader, result
            finally:
                # Release the joiner even if the code under test missed a wakeup.
                if not result.done():
                    downloader.state = downloader.CANCELLED
                    downloader.progress_event.set()

    def test_failed_reopen_after_close_error_wakes_join(self):
        with self.waiting_at_full_progress() as (downloader, result):
            downloader.RETRY_DELAY = 0
            downloader.file_pointer = FailedFlush()
            with (
                patch.object(downloader, "_do_download"),
                patch("lutris.util.downloader.open", side_effect=PermissionError("cannot reopen")),
            ):
                downloader.async_download()
            with self.assertRaisesRegex(PermissionError, "cannot reopen"):
                result.result(timeout=2)
            self.assertEqual(downloader.state, downloader.ERROR)

    def test_successful_retry_after_close_error_wakes_join(self):
        with self.waiting_at_full_progress() as (downloader, result):
            downloader.RETRY_DELAY = 0
            downloader.file_pointer = FailedFlush()
            with patch.object(downloader, "_do_download") as transfer, patch("lutris.util.downloader.open") as reopen:
                downloader.async_download()
            self.assertTrue(result.result(timeout=2))
            self.assertEqual(transfer.call_count, 2)
            reopen.return_value.close.assert_called_once()

    def test_cancel_wakes_join_even_if_unlink_fails(self):
        with self.waiting_at_full_progress() as (downloader, result):
            with patch("os.path.isfile", return_value=True), patch("os.remove", side_effect=OSError("unlink failed")):
                with self.assertRaisesRegex(OSError, "unlink failed"):
                    downloader.cancel()
            downloader.on_download_completed()
            self.assertFalse(result.result(timeout=2))

    def test_failure_wakes_join_even_if_close_fails(self):
        with self.waiting_at_full_progress() as (downloader, result):
            downloader.file_pointer = FailedFlush()
            with self.assertRaisesRegex(OSError, "flush failed"):
                downloader.on_download_failed(RuntimeError("download failed"))
            with self.assertRaisesRegex(RuntimeError, "download failed"):
                result.result(timeout=2)

    def test_cancellation_during_close_is_preserved(self):
        downloader = self.make_downloader()
        downloader.state = downloader.DOWNLOADING

        def cancel_during_close():
            downloader.file_pointer = None
            downloader.cancel()

        downloader.file_pointer = Mock()
        downloader.file_pointer.close.side_effect = cancel_during_close
        downloader.on_download_completed()
        self.assertEqual(downloader.state, downloader.CANCELLED)

    def test_completion_failure_and_cancel_all_set_the_event(self):
        for finish in (
            lambda dl: dl.on_download_completed(),
            lambda dl: dl.on_download_failed(RuntimeError("broken")),
            lambda dl: dl.cancel(),
        ):
            downloader = self.make_downloader()
            downloader.state = downloader.DOWNLOADING
            finish(downloader)
            self.assertTrue(downloader.progress_event.is_set())

    def test_join_raises_when_the_download_fails_before_any_data(self):
        join_is_waiting = threading.Event()

        class SignallingEvent(threading.Event):
            def wait(self, timeout=None):
                join_is_waiting.set()
                return super().wait(timeout)

        def fail_once_join_waits(_downloader):
            join_is_waiting.wait()
            raise RuntimeError("404 Not Found")

        downloader = self.make_downloader()
        downloader.RETRY_ATTEMPTS = 1
        downloader.progress_event = SignallingEvent()
        outcome = {}

        def run_join():
            try:
                downloader.join()
            except RuntimeError as ex:
                outcome["raised"] = str(ex)

        with patch.object(NoFileDownloader, "_do_download", fail_once_join_waits):
            downloader.start()
            joiner = threading.Thread(target=run_join, daemon=True)
            joiner.start()
            joiner.join(timeout=10)
        self.assertFalse(joiner.is_alive(), "join() never returned")
        self.assertEqual(outcome.get("raised"), "404 Not Found")
