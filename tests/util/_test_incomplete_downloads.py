"""Tests with downloads that end early or can't be written, against a real local server.
See https://github.com/lutris/lutris/issues/4413"""

import os
import random
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests
from urllib3.response import HTTPResponse

from lutris.util.download_progress import DownloadProgress
from lutris.util.downloader import BaseDownloader, DownloadStallError, SimpleDownloader
from lutris.util.gog_downloader import GOGDownloader


class FlakyServer(ThreadingHTTPServer):
    """Serves one file, and closes the connection early for the first few requests."""

    daemon_threads = True

    def __init__(self, data: bytes) -> None:
        super().__init__(("127.0.0.1", 0), FlakyHandler)
        self.data = data
        self.headers = {"ETag": '"1"'}
        self.supports_ranges = True
        self.supports_if_range = True
        self.sent_bytes = 0
        self.cut_after: list[int] = []  # for each request, the number of bytes sent before it is cut off
        self.last_chunk_delay = 0.0  # seconds before the last 1000 bytes of each response
        self.error_status: int | None = None  # sent instead of the file
        self.requested_offsets: list[int] = []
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
        self.send_response(206 if is_partial else 200)
        if is_partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(self.server.data)))
        if self.server.supports_ranges:
            self.send_header("Accept-Ranges", "bytes")
        for name, value in self.server.headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()

    def do_GET(self):
        size = len(self.server.data)
        match = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "") if self.server.supports_ranges else None
        condition = self.headers.get("If-Range")
        if self.server.supports_if_range and condition and condition not in self.server.headers.values():
            match = None  # The file has changed
        start, end = (int(match[1]), int(match[2] or size - 1)) if match else (0, size - 1)
        with self.server.lock:
            self.server.requested_offsets.append(start)
            body = self.server.data[start : end + 1]
            if self.server.cut_after:
                body = body[: self.server.cut_after.pop(0)]
            self.server.sent_bytes += len(body)
        if self.server.error_status:
            self.send_error(self.server.error_status)
            return
        if match and start >= size:
            self.send_error(416)
            return
        self.send_headers(start, end, is_partial=bool(match))
        if self.server.last_chunk_delay:
            self.wfile.write(body[:-1000])
            time.sleep(self.server.last_chunk_delay)
            body = body[-1000:]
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
        patcher = patch.object(BaseDownloader, "RECONNECT_DELAY", 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_downloader(self, cls=SimpleDownloader, min_chunk_size=1000):
        downloader = cls(self.server.url, self.dest, overwrite=True, chunk_size=1000)
        downloader.RETRY_DELAY = 0.01
        downloader.MIN_CHUNK_SIZE = min_chunk_size  # GOG files are only split into ranges above twice this size
        return downloader

    def download(self, downloader):
        downloader.start()
        downloader.thread.join(timeout=20)
        self.assertFalse(downloader.thread.is_alive(), "The download hangs")
        return downloader

    def assert_downloaded(self, downloader):
        self.assertEqual(downloader.state, downloader.COMPLETED, downloader.error)
        with open(self.dest, "rb") as dest_file:
            self.assertEqual(dest_file.read(), self.server.data)


class TestConnectionClosedEarly(DownloadTestCase):
    def use_lenient_urllib3(self):
        """Do not report missing data, like urllib3 1.x"""
        original_init = HTTPResponse.__init__

        def init(response, *args, **kwargs):
            kwargs["enforce_content_length"] = False
            original_init(response, *args, **kwargs)

        patcher = patch.object(HTTPResponse, "__init__", init)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_simple_download(self):
        self.use_lenient_urllib3()
        self.server.cut_after = [30_000]
        self.assert_downloaded(self.download(self.make_downloader()))
        self.assertEqual(self.server.requested_offsets, [0, 30_000])

    def test_gog_ranges(self):
        self.use_lenient_urllib3()
        self.server.cut_after = [10_000] * 2
        self.assert_downloaded(self.download(self.make_downloader(GOGDownloader)))

    def test_small_gog_file(self):
        self.use_lenient_urllib3()
        self.server.cut_after = [30_000]
        self.assert_downloaded(self.download(self.make_downloader(GOGDownloader, min_chunk_size=1_000_000)))
        self.assertEqual(self.server.requested_offsets, [0, 0])

    def test_small_gog_file_gives_up(self):
        self.server.cut_after = [30_000] * 50
        downloader = self.download(self.make_downloader(GOGDownloader, min_chunk_size=1_000_000))
        self.assertEqual(downloader.state, downloader.ERROR)
        self.assertEqual(len(self.server.requested_offsets), 4)

    def test_small_gog_file_http_errors(self):
        """Only errors that may be temporary are worth another attempt"""
        for status, num_requests in ((404, 1), (403, 1), (503, 3)):
            with self.subTest(status=status):
                self.server.error_status = status
                self.server.requested_offsets.clear()
                downloader = self.download(self.make_downloader(GOGDownloader, min_chunk_size=1_000_000))
                self.assertEqual(downloader.state, downloader.ERROR)
                self.assertEqual(len(self.server.requested_offsets), num_requests)

    def test_gog_ranges_http_error(self):
        self.server.error_status = 403
        downloader = self.download(self.make_downloader(GOGDownloader))
        self.assertEqual(downloader.state, downloader.ERROR)
        offsets = self.server.requested_offsets
        self.assertEqual(len(offsets), len(set(offsets)), "A range was requested again")


class TestStallAtTheEnd(DownloadTestCase):
    """When the last chunk is so slow that it counts as a stall, we still have the entire file"""

    def download_with_slow_end(self, cls=SimpleDownloader, **kwargs):
        self.server.last_chunk_delay = 0.6
        downloader = self.make_downloader(cls, **kwargs)
        downloader.LOW_SPEED_LIMIT = 10**12  # so that any chunk after LOW_SPEED_TIME is a stall
        downloader.LOW_SPEED_TIME = 0.5
        self.assert_downloaded(self.download(downloader))
        self.assertEqual(self.server.sent_bytes, len(self.server.data), "Something was downloaded again")

    def test_simple_download(self):
        self.download_with_slow_end()

    def test_simple_download_that_can_not_resume(self):
        self.server.headers = {}
        self.download_with_slow_end()

    def test_gog_ranges(self):
        self.download_with_slow_end(GOGDownloader)

    def test_small_gog_file(self):
        self.download_with_slow_end(GOGDownloader, min_chunk_size=1_000_000)


class DiskFile:
    """A file that uses the given function to write."""

    def __init__(self, file, write, close_error=None):
        self.file = file
        self.close_error = close_error
        self.seek = file.seek
        self.write = lambda data: write(file, data)

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.file.close()
        if self.close_error:
            raise self.close_error


class TestGOGWriter(DownloadTestCase):
    def use_disk(self, write, close_error=None):
        """Have the writer thread call write(file, data) to write, and raise 'close_error' when it closes the file."""
        real_open = open

        def open_file(path, mode):
            file = real_open(path, mode)
            return DiskFile(file, write, close_error) if mode == "r+b" else file

        patcher = patch("lutris.util.gog_downloader.open", open_file, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_full_disk(self):
        """The workers must not wait forever for a writer that has failed"""

        def write(_file, _data):
            time.sleep(0.2)  # so that the queue is full
            raise OSError("No space left on device")

        self.use_disk(write)
        downloader = self.download(self.make_downloader(GOGDownloader))
        self.assertEqual(downloader.state, downloader.ERROR)
        self.assertIn("No space left", str(downloader.error))
        self.assertTrue(downloader._write_queue.empty())

    def test_error_on_close(self):
        """The writer must not wait for a second sentinel if it fails after the first one"""
        self.use_disk(lambda file, data: file.write(data), close_error=OSError("No space left on device"))
        downloader = self.download(self.make_downloader(GOGDownloader))
        self.assertEqual(downloader.state, downloader.ERROR)
        self.assertIn("No space left", str(downloader.error))

    def test_slow_disk(self):
        """The download is not complete before everything is written, however long that takes"""

        def write(file, data):
            time.sleep(0.01)
            file.write(data)

        self.use_disk(write)
        real_join = threading.Thread.join

        def impatient_join(thread, timeout=None):
            real_join(thread, None if timeout is None else min(timeout, 0.1))

        downloader = self.make_downloader(GOGDownloader)
        with patch.object(threading.Thread, "join", impatient_join):
            downloader.start()
            real_join(downloader.thread, 20)
        self.assert_downloaded(downloader)


class TestSimpleDownloaderResume(DownloadTestCase):
    def fail_once(self, downloader):
        """Interrupt the download so that it fails, as if we had given up on it."""
        self.server.cut_after = [30_000]
        with patch.object(downloader, "_get_retry_delay", return_value=None):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.ERROR)

    def test_continues_where_it_left_off(self):
        self.server.cut_after = [10_000] * 9
        self.assert_downloaded(self.download(self.make_downloader()))
        self.assertEqual(self.server.requested_offsets, list(range(0, 100_000, 10_000)))
        self.assertEqual(self.server.sent_bytes, len(self.server.data))

    def test_continues_with_a_weak_etag_and_a_date(self):
        self.server.headers = {"ETag": 'W/"1"', "Last-Modified": "Tue, 22 Dec 2026 10:00:00 GMT"}
        self.server.cut_after = [30_000]
        self.assert_downloaded(self.download(self.make_downloader()))
        self.assertEqual(self.server.requested_offsets, [0, 30_000])

    def test_starts_over_if_it_can_not_continue(self):
        for name, value in (("supports_ranges", False), ("headers", {}), ("headers", {"ETag": 'W/"1"'})):
            with self.subTest(**{name: value}), patch.object(self.server, name, value):
                self.server.requested_offsets.clear()
                self.server.cut_after = [30_000]
                self.assert_downloaded(self.download(self.make_downloader()))
                self.assertEqual(self.server.requested_offsets, [0, 0])

    def test_gives_up_if_it_never_gets_further(self):
        self.server.supports_ranges = False
        self.server.cut_after = [30_000] * 50
        downloader = self.download(self.make_downloader())
        self.assertEqual(downloader.state, downloader.ERROR)
        self.assertEqual(len(self.server.requested_offsets), 4)

    def test_starts_over_if_the_file_has_changed(self):
        # A server that doesn't know If-Range sends a part of the new file, or an error if that is shorter
        for supports_if_range, new_size, requested_offsets in (
            (True, 100_000, [0, 0]),
            (False, 90_000, [0, 30_000, 0]),
            (False, 20_000, [0, 30_000, 0]),
        ):
            with self.subTest(supports_if_range=supports_if_range, new_size=new_size):
                self.server.requested_offsets.clear()
                self.server.headers = {"ETag": '"1"'}
                self.server.supports_if_range = supports_if_range
                downloader = self.make_downloader()
                self.fail_once(downloader)
                self.server.data = random.Random(new_size).randbytes(new_size)
                self.server.headers = {"ETag": '"2"'}
                downloader.reset()
                self.assert_downloaded(self.download(downloader))
                self.assertEqual(self.server.requested_offsets, requested_offsets)

    def test_retry_button_resumes_a_failed_download(self):
        downloader = self.make_downloader()
        self.fail_once(downloader)
        downloader.reset()  # This and starting it again is what the retry button does
        self.assert_downloaded(self.download(downloader))
        self.assertEqual(self.server.requested_offsets, [0, 30_000])

    def test_error_after_the_last_byte(self):
        """Nothing is requested again if the file is already complete"""
        for use_retry_button in (False, True):
            with self.subTest(use_retry_button=use_retry_button):
                self.server.requested_offsets.clear()
                downloader = self.make_downloader()
                get_retry_delay = (lambda *_args: None) if use_retry_button else downloader._get_retry_delay
                with (
                    patch.object(downloader, "_check_received_size", side_effect=requests.ConnectionError()),
                    patch.object(downloader, "_get_retry_delay", get_retry_delay),
                ):
                    self.download(downloader)
                if use_retry_button:
                    self.assertEqual(downloader.state, downloader.ERROR)
                    downloader.reset()
                    self.download(downloader)
                self.assert_downloaded(downloader)
                self.assertEqual(downloader.check_progress(), 1.0)
                self.assertEqual(self.server.requested_offsets, [0])

    def test_does_not_resume_a_cancelled_download(self):
        downloader = self.make_downloader()
        self.fail_once(downloader)
        self.assertTrue(os.path.exists(self.dest))
        downloader.cancel()
        self.assertFalse(os.path.exists(self.dest))
        downloader.reset()
        self.assert_downloaded(self.download(downloader))
        self.assertEqual(self.server.requested_offsets, [0, 0])


class TestGOGDownloaderResume(DownloadTestCase):
    def test_ranges_continue_where_they_left_off(self):
        self.server.cut_after = [10_000] * 4
        downloader = self.download(self.make_downloader(GOGDownloader))
        self.assert_downloaded(downloader)
        self.assertEqual(downloader.downloaded_size, len(self.server.data))
        self.assertEqual(self.server.sent_bytes, len(self.server.data))

    def test_ranges_continue_in_a_full_response(self):
        self.server.cut_after = [10_000] * 4
        downloader = self.make_downloader(GOGDownloader)
        with patch.object(downloader, "_probe_server", return_value=(self.server.url, len(self.server.data), True)):
            self.server.supports_ranges = False
            self.download(downloader)
        self.assert_downloaded(downloader)
        self.assertEqual(downloader.downloaded_size, len(self.server.data))

    def test_retry_button_keeps_unfinished_ranges(self):
        self.server.cut_after = [10_000] * 4
        downloader = self.make_downloader(GOGDownloader)
        with patch.object(downloader, "_get_retry_delay", return_value=None):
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
            patch.object(downloader, "_get_retry_delay", return_value=None),
            patch.object(GOGDownloader, "_writer_loop", fail_after_buffering),
        ):
            self.download(downloader)
        self.assertEqual(downloader.state, downloader.ERROR)
        progress = DownloadProgress(self.dest)
        self.assertTrue(progress.load())
        self.assertEqual(progress.get_completed_size(), 0)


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


class TestRetryDelay(TestCase):
    def setUp(self):
        self.now = 1000.0
        patcher = patch("lutris.util.downloader.get_time", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.downloader = SimpleDownloader("https://example.com/game.bin", "/nonexistent")

    def get_delays(self, error):
        return [self.downloader._get_retry_delay(error, num_failures) for num_failures in (1, 2, 3)]

    def test_unreachable_server_fails_quickly(self):
        self.assertEqual(self.get_delays(requests.ConnectionError()), [2, 2, None])

    def test_lost_connection_gets_time_to_return(self):
        self.downloader._last_data_at = self.now
        self.now += 299
        for error in (requests.ConnectionError(), requests.Timeout(), DownloadStallError(0, 30)):
            self.assertEqual(self.get_delays(error), [5, 5, 5])
        self.now += 1
        self.assertEqual(self.get_delays(requests.ConnectionError()), [2, 2, None])

    def test_server_errors_are_not_a_lost_connection(self):
        self.downloader._last_data_at = self.now
        self.assertEqual(self.get_delays(requests.HTTPError("503")), [2, 2, None])
