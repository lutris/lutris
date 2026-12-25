"""Tests that downloads survive a lost connection, against a real local server.
See https://github.com/lutris/lutris/issues/4413"""

import os
import random
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests

from lutris.util.download_progress import DownloadProgress
from lutris.util.downloader import DownloadStallError, RetryTracker, SimpleDownloader
from lutris.util.gog_downloader import GOGDownloader


class FlakyServer(ThreadingHTTPServer):
    """Serves one file, and closes the connection early for the first few requests."""

    daemon_threads = True

    def __init__(self, data: bytes) -> None:
        super().__init__(("127.0.0.1", 0), FlakyHandler)
        self.data = data
        self.etag = '"1"'
        self.supports_ranges = True
        self.cut_after: list[int] = []  # for each request, the number of bytes sent before it is cut off
        self.requested_offsets: list[int] = []
        self.sent_bytes = 0
        self.lock = threading.Lock()

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d/game.bin" % self.server_port


class FlakyHandler(BaseHTTPRequestHandler):
    server: FlakyServer

    def log_message(self, *_args):
        pass

    def do_HEAD(self):
        self.send_headers(0, len(self.server.data) - 1, is_partial=False)

    def send_headers(self, start, end, is_partial):
        size = len(self.server.data)
        self.send_response(206 if is_partial else 200)
        if is_partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if self.server.supports_ranges:
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", self.server.etag)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()

    def do_GET(self):
        size = len(self.server.data)
        match = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        is_partial = bool(match) and self.server.supports_ranges
        start, end = (int(match[1]), int(match[2] or size - 1)) if match and is_partial else (0, size - 1)
        with self.server.lock:
            self.server.requested_offsets.append(start)
            body = self.server.data[start : end + 1]
            if self.server.cut_after:
                body = body[: self.server.cut_after.pop(0)]
            self.server.sent_bytes += len(body)
        self.send_headers(start, end, is_partial)
        self.wfile.write(body)


class DownloadTestCase(TestCase):
    def setUp(self):
        tmp_dir = TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        self.dest = os.path.join(tmp_dir.name, "game.bin")
        self.server = FlakyServer(random.Random(4413).randbytes(100_000))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patcher = patch.object(RetryTracker, "RECONNECT_DELAY", 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_downloader(self, cls=SimpleDownloader):
        downloader = cls(self.server.url, self.dest, overwrite=True, chunk_size=1000)
        downloader.RETRY_DELAY = 0.01
        return downloader

    def assert_downloaded(self, downloader):
        self.assertEqual(downloader.state, downloader.COMPLETED, downloader.error)
        self.assertEqual(downloader.downloaded_size, len(self.server.data))
        with open(self.dest, "rb") as dest_file:
            self.assertEqual(dest_file.read(), self.server.data)


class TestSimpleDownloaderResume(DownloadTestCase):
    def download(self, downloader=None):
        downloader = downloader or self.make_downloader()
        downloader.start()
        downloader.thread.join(timeout=20)
        return downloader

    def test_continues_where_it_left_off(self):
        self.server.cut_after = [30_000]
        self.assert_downloaded(self.download())
        self.assertEqual(self.server.requested_offsets, [0, 30_000])
        self.assertEqual(self.server.sent_bytes, len(self.server.data))

    def test_any_number_of_interruptions_is_fine_with_progress(self):
        self.server.cut_after = [10_000] * 9
        self.assert_downloaded(self.download())
        self.assertEqual(self.server.sent_bytes, len(self.server.data))

    def test_starts_over_without_range_support(self):
        self.server.supports_ranges = False
        self.server.cut_after = [30_000]
        self.assert_downloaded(self.download())
        self.assertEqual(self.server.requested_offsets, [0, 0])

    def test_gives_up_if_it_never_gets_further(self):
        self.server.supports_ranges = False
        self.server.cut_after = [30_000] * 50
        downloader = self.download()
        self.assertEqual(downloader.state, downloader.ERROR)
        self.assertLess(len(self.server.requested_offsets), 6)

    def test_starts_over_if_the_file_has_changed(self):
        self.server.cut_after = [30_000]
        original_wait = SimpleDownloader._wait_to_retry

        def change_file(downloader, delay):
            self.server.data = self.server.data[::-1]
            self.server.etag = '"2"'
            original_wait(downloader, delay)

        with patch.object(SimpleDownloader, "_wait_to_retry", change_file):
            downloader = self.download()
        self.assert_downloaded(downloader)
        self.assertEqual(self.server.requested_offsets, [0, 30_000, 0])

    def test_retry_button_resumes_a_failed_download(self):
        self.server.cut_after = [30_000]
        downloader = self.make_downloader()
        with patch.object(RetryTracker, "get_delay", return_value=None):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.ERROR)

        # This is what the retry button does
        downloader.reset()
        self.assert_downloaded(self.download(downloader))
        self.assertEqual(self.server.requested_offsets, [0, 30_000])

    def test_does_not_resume_a_cancelled_download(self):
        self.server.cut_after = [30_000]
        downloader = self.make_downloader()
        with patch.object(SimpleDownloader, "_wait_to_retry", lambda dl, _delay: dl.cancel()):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.CANCELLED)
        self.assertFalse(os.path.exists(self.dest))

        downloader.reset()
        self.assert_downloaded(self.download(downloader))
        self.assertEqual(self.server.requested_offsets, [0, 0])

    def test_does_not_build_on_a_file_that_failed_to_close(self):
        downloader = self.make_downloader()
        self.server.cut_after = [30_000]
        with patch.object(RetryTracker, "get_delay", return_value=None):
            self.download(downloader)
        with open(self.dest, "rb") as real_file, patch.object(downloader, "file_pointer") as file_pointer:
            file_pointer.fileno = real_file.fileno
            file_pointer.close.side_effect = OSError("disk full")
            with self.assertRaises(OSError):
                downloader._close_destination()
        self.assertIsNone(downloader._resume_info)


class TestGOGDownloaderResume(DownloadTestCase):
    def download(self, downloader=None):
        downloader = downloader or self.make_downloader(GOGDownloader)
        downloader.MIN_CHUNK_SIZE = 1000
        downloader.start()
        downloader.thread.join(timeout=20)
        return downloader

    def test_ranges_continue_where_they_left_off(self):
        self.server.cut_after = [10_000] * 4
        self.assert_downloaded(self.download())
        self.assertEqual(self.server.sent_bytes, len(self.server.data))

    def test_retry_button_keeps_unfinished_ranges(self):
        self.server.cut_after = [10_000] * 4
        downloader = self.make_downloader(GOGDownloader)
        with patch.object(RetryTracker, "get_delay", return_value=None):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.ERROR)

        downloader.reset()
        self.assert_downloaded(self.download(downloader))
        # Workers stop when another one fails, so a few chunks they had already received can be lost
        self.assertLess(self.server.sent_bytes, len(self.server.data) + 40_000)
        self.assertFalse(os.path.exists(DownloadProgress.progress_path_for(self.dest)))

    def test_unwritten_data_is_not_recorded_after_a_disk_error(self):
        downloader = self.make_downloader(GOGDownloader)

        def fail_after_buffering(dl):
            offset, data, range_start, _range_end = dl._write_queue.get()
            dl._written_offsets[range_start] = offset + len(data)  # written, but lost when flushing
            dl._writer_error = OSError("disk full")
            dl._writer_error_event.set()

        # One range fails by itself, so there is a download error besides the disk error
        self.server.cut_after = [10_000] * 4
        with (
            patch.object(RetryTracker, "get_delay", return_value=None),
            patch.object(GOGDownloader, "_writer_loop", fail_after_buffering),
        ):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.ERROR)
        progress = DownloadProgress(self.dest)
        self.assertTrue(progress.load())
        self.assertEqual(progress.get_completed_size(), 0)

    def test_small_files_are_retried(self):
        self.server.cut_after = [30_000]
        downloader = self.make_downloader(GOGDownloader)
        with patch.object(downloader, "_calculate_ranges", side_effect=AssertionError("should not be parallel")):
            downloader.start()
            downloader.thread.join(timeout=20)
        self.assert_downloaded(downloader)


class TestSplitRange(TestCase):
    def test_split_range_survives_reloading(self):
        with TemporaryDirectory() as tmp_dir:
            progress = DownloadProgress(os.path.join(tmp_dir, "game.bin"))
            progress.create("https://example.com", 200, [(0, 99), (100, 199)])
            progress.split_range(0, 99, 40)
            progress.split_range(100, 199, 100)  # Nothing was downloaded
            self.assertTrue(progress.load())
            self.assertEqual(progress.get_remaining_ranges(), [(40, 99), (100, 199)])
            self.assertEqual(progress.get_completed_size(), 40)


class TestRetryTracker(TestCase):
    def setUp(self):
        self.now = 1000.0
        patcher = patch("lutris.util.downloader.get_time", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.retries = RetryTracker(max_attempts=3, delay=2, reconnect_time=300)

    def get_delay(self, error=None, received_data=False, has_progressed=False):
        return self.retries.get_delay(error or requests.ConnectionError(), received_data, has_progressed)

    def test_unreachable_server_fails_quickly(self):
        self.assertEqual([self.get_delay() for _ in range(3)], [2, 2, None])

    def test_lost_connection_gets_time_to_return(self):
        self.assertEqual(self.get_delay(received_data=True, has_progressed=True), 2)
        for _ in range(50):
            self.now += 5.5
            self.assertEqual(self.get_delay(), RetryTracker.RECONNECT_DELAY)
        self.now += 100
        self.assertEqual([self.get_delay() for _ in range(3)], [2, 2, None])

    def test_server_errors_are_not_a_lost_connection(self):
        self.get_delay(received_data=True, has_progressed=True)
        error = requests.HTTPError("503")
        self.assertEqual([self.get_delay(error) for _ in range(3)], [2, 2, None])

    def test_stalling_without_progress_gives_up(self):
        error = DownloadStallError(0, 30)
        self.assertEqual([self.get_delay(error, received_data=True) for _ in range(3)], [2, 2, None])
