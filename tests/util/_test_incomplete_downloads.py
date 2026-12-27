"""Tests with downloads that end early or can't be written, against a real local server."""

import os
import random
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from urllib3.response import HTTPResponse

from lutris.util.downloader import SimpleDownloader
from lutris.util.gog_downloader import GOGDownloader


class FlakyServer(ThreadingHTTPServer):
    """Serves one file, and closes the connection early for the first few requests."""

    daemon_threads = True

    def __init__(self, data: bytes) -> None:
        super().__init__(("127.0.0.1", 0), FlakyHandler)
        self.data = data
        self.cut_after: list[int] = []  # for each request, the number of bytes sent before it is cut off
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
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()

    def do_GET(self):
        size = len(self.server.data)
        match = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        start, end = (int(match[1]), int(match[2] or size - 1)) if match else (0, size - 1)
        with self.server.lock:
            self.server.requested_offsets.append(start)
            body = self.server.data[start : end + 1]
            if self.server.cut_after:
                body = body[: self.server.cut_after.pop(0)]
        if self.server.error_status:
            self.send_error(self.server.error_status)
            return
        self.send_headers(start, end, is_partial=bool(match))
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
        self.assertEqual(self.server.requested_offsets, [0, 0])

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
        self.assertEqual(len(self.server.requested_offsets), 3)

    def test_small_gog_file_http_errors(self):
        """Only errors that may be temporary are worth another attempt"""
        for status, num_requests in ((404, 1), (403, 1), (503, 3)):
            with self.subTest(status=status):
                self.server.error_status = status
                self.server.requested_offsets.clear()
                downloader = self.download(self.make_downloader(GOGDownloader, min_chunk_size=1_000_000))
                self.assertEqual(downloader.state, downloader.ERROR)
                self.assertEqual(len(self.server.requested_offsets), num_requests)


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
