"""Tests for the GOG multi-connection parallel downloader."""

import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lutris.util.download_progress import DownloadProgress
from lutris.util.downloader import DEFAULT_CHUNK_SIZE, BaseDownloader
from lutris.util.gog_downloader import GOGDownloader


def response_mock(**attrs):
    """A stand-in for a streaming requests.Response.

    The downloader consumes responses with ``with``, so ``__enter__`` has to hand
    back the same object the test configured rather than a fresh auto-mock.
    """
    response = MagicMock(**attrs)
    response.__enter__.return_value = response
    return response


class TestGOGDownloaderInit(TestCase):
    """Test GOGDownloader initialization."""

    def test_inherits_from_downloader(self):
        """GOGDownloader must share the BaseDownloader interface for API compat."""
        self.assertTrue(issubclass(GOGDownloader, BaseDownloader))

    def test_default_workers(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin")
        self.assertEqual(dl.num_workers, GOGDownloader.DEFAULT_WORKERS)

    def test_custom_workers(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=8)
        self.assertEqual(dl.num_workers, 8)

    def test_min_workers_clamped(self):
        """Workers should be at least 1."""
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=0)
        self.assertEqual(dl.num_workers, 1)

    def test_negative_workers_clamped(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=-5)
        self.assertEqual(dl.num_workers, 1)

    def test_has_parallel_session(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin")
        self.assertIsNotNone(dl._parallel_session)

    def test_has_download_lock(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin")
        self.assertIsInstance(dl._download_lock, type(threading.Lock()))

    def test_default_chunk_size(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin")
        self.assertEqual(dl.chunk_size, DEFAULT_CHUNK_SIZE)

    def test_repr(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=4)
        self.assertIn("GOG parallel downloader", repr(dl))
        self.assertIn("4 workers", repr(dl))

    def test_passes_params_to_parent(self):
        dl = GOGDownloader(
            "https://example.com/file.bin",
            "/tmp/test.bin",
            overwrite=True,
            referer="https://gog.com",
        )
        self.assertEqual(dl.url, "https://example.com/file.bin")
        self.assertEqual(dl.dest, "/tmp/test.bin")
        self.assertTrue(dl.overwrite)
        self.assertEqual(dl.referer, "https://gog.com")


class TestBuildRequestHeaders(TestCase):
    """Test HTTP header construction."""

    def test_basic_headers(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin")
        headers = dl._build_request_headers()
        self.assertIn("User-Agent", headers)
        self.assertIn("Lutris/", headers["User-Agent"])

    def test_referer_header(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", referer="https://gog.com")
        headers = dl._build_request_headers()
        self.assertEqual(headers["Referer"], "https://gog.com")

    def test_custom_headers(self):
        dl = GOGDownloader(
            "https://example.com/file.bin",
            "/tmp/test.bin",
            headers={"X-Custom": "value"},
        )
        headers = dl._build_request_headers()
        self.assertEqual(headers["X-Custom"], "value")


class TestCalculateRanges(TestCase):
    """Test byte range calculation for parallel downloads."""

    def test_even_split(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=4)
        ranges = dl._calculate_ranges(1000)
        self.assertEqual(len(ranges), 4)
        self.assertEqual(ranges[0], (0, 249))
        self.assertEqual(ranges[1], (250, 499))
        self.assertEqual(ranges[2], (500, 749))
        self.assertEqual(ranges[3], (750, 999))

    def test_uneven_split(self):
        """Last worker gets the remainder."""
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=3)
        ranges = dl._calculate_ranges(100)
        self.assertEqual(len(ranges), 3)
        self.assertEqual(ranges[0], (0, 32))
        self.assertEqual(ranges[1], (33, 65))
        self.assertEqual(ranges[2], (66, 99))  # Last worker gets remainder

    def test_single_worker(self):
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=1)
        ranges = dl._calculate_ranges(1000)
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0], (0, 999))

    def test_covers_entire_file(self):
        """All byte ranges together should cover the entire file."""
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=7)
        file_size = 10_000_000
        ranges = dl._calculate_ranges(file_size)
        total = sum(end - start + 1 for start, end in ranges)
        self.assertEqual(total, file_size)

    def test_no_gaps_or_overlaps(self):
        """Byte ranges must be contiguous with no gaps or overlaps."""
        dl = GOGDownloader("https://example.com/file.bin", "/tmp/test.bin", num_workers=5)
        ranges = dl._calculate_ranges(123456)
        for i in range(len(ranges) - 1):
            self.assertEqual(ranges[i][1] + 1, ranges[i + 1][0], f"Gap between range {i} and {i + 1}")


class TestProbeServer(TestCase):
    """Test server probing for capabilities."""

    def test_probe_with_range_support(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")

        mock_resp = response_mock()
        mock_resp.url = "https://cdn.gog.com/resolved/file.bin"
        mock_resp.headers = {"Content-Length": "104857600", "Accept-Ranges": "bytes"}
        mock_resp.raise_for_status = MagicMock()

        with patch.object(dl._parallel_session, "head", return_value=mock_resp):
            url, size, supports = dl._probe_server({})

        self.assertEqual(url, "https://cdn.gog.com/resolved/file.bin")
        self.assertEqual(size, 104857600)
        self.assertTrue(supports)

    def test_probe_without_range_header_but_206_response(self):
        """Test fallback Range probe when Accept-Ranges header is missing."""
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {"Content-Length": "50000000"}
        mock_head_resp.raise_for_status = MagicMock()

        mock_get_resp = response_mock()
        mock_get_resp.status_code = 206

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", return_value=mock_get_resp):
                _url, _size, supports = dl._probe_server({})

        self.assertTrue(supports)

    def test_probe_no_range_support(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {"Content-Length": "50000000", "Accept-Ranges": "none"}
        mock_head_resp.raise_for_status = MagicMock()

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            _url, _size, supports = dl._probe_server({})

        self.assertFalse(supports)

    def test_probe_no_content_length(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")

        mock_resp = response_mock()
        mock_resp.url = "https://cdn.gog.com/file.bin"
        mock_resp.headers = {}
        mock_resp.raise_for_status = MagicMock()

        with patch.object(dl._parallel_session, "head", return_value=mock_resp):
            _url, size, supports = dl._probe_server({})

        self.assertEqual(size, 0)
        self.assertFalse(supports)


class TestFallbackToSingleStream(TestCase):
    """Test cases where parallel download falls back to single-stream."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_fallback_when_no_range_support(self):
        dest = str(self.tmp_path / "file.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)

        test_data = b"Hello, World!"

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {"Content-Length": str(len(test_data)), "Accept-Ranges": "none"}
        mock_head_resp.raise_for_status = MagicMock()

        mock_get_resp = response_mock()
        mock_get_resp.headers = {"Content-Length": str(len(test_data))}
        mock_get_resp.raise_for_status = MagicMock()
        mock_get_resp.iter_content = MagicMock(return_value=[test_data])

        dl.stop_request = threading.Event()

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", return_value=mock_get_resp):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        self.assertTrue(os.path.isfile(dest))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), test_data)

    def test_fallback_when_file_too_small(self):
        dest = str(self.tmp_path / "small.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)

        # File smaller than MIN_CHUNK_SIZE * 2
        small_size = GOGDownloader.MIN_CHUNK_SIZE - 1
        test_data = b"x" * 100

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {
            "Content-Length": str(small_size),
            "Accept-Ranges": "bytes",
        }
        mock_head_resp.raise_for_status = MagicMock()

        mock_get_resp = response_mock()
        mock_get_resp.headers = {"Content-Length": str(len(test_data))}
        mock_get_resp.raise_for_status = MagicMock()
        mock_get_resp.iter_content = MagicMock(return_value=[test_data])

        dl.stop_request = threading.Event()

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", return_value=mock_get_resp):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)


class TestParallelDownload(TestCase):
    """Test multi-connection parallel download."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_parallel_download_writes_correct_data(self):
        """Verify parallel download correctly assembles a file from ranges."""
        dest = str(self.tmp_path / "parallel.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)

        file_size = 2000  # 2000 bytes, split into 2x 1000-byte chunks
        data = bytes(range(256)) * (file_size // 256 + 1)
        data = data[:file_size]

        # Probe returns Range support
        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/resolved.bin"
        mock_head_resp.headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        mock_head_resp.raise_for_status = MagicMock()

        # Worker responses return the correct byte range
        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            range_header = headers.get("Range", "")
            if range_header:
                parts = range_header.replace("bytes=", "").split("-")
                start, end = int(parts[0]), int(parts[1])
                chunk = data[start : end + 1]
                resp.status_code = 206
                resp.iter_content = MagicMock(return_value=[chunk])
            else:
                resp.status_code = 200
                resp.iter_content = MagicMock(return_value=[data])
            return resp

        dl.stop_request = threading.Event()
        dl.MIN_CHUNK_SIZE = 100  # Lower threshold for testing

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        with open(dest, "rb") as f:
            result = f.read()
        self.assertEqual(result, data)
        self.assertEqual(dl.downloaded_size, file_size)

    def test_parallel_download_with_four_workers(self):
        """Test 4 workers downloading a file."""
        dest = str(self.tmp_path / "four_workers.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=4)

        file_size = 4000
        data = b"A" * 1000 + b"B" * 1000 + b"C" * 1000 + b"D" * 1000

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        mock_head_resp.raise_for_status = MagicMock()

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            range_header = headers.get("Range", "")
            parts = range_header.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            chunk = data[start : end + 1]
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[chunk])
            return resp

        dl.stop_request = threading.Event()
        dl.MIN_CHUNK_SIZE = 100

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        with open(dest, "rb") as f:
            result = f.read()
        self.assertEqual(result, data)


class TestDownloadRange(TestCase):
    """Test individual range download worker."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_download_range_writes_to_correct_offset(self):
        dest = str(self.tmp_path / "range_test.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()

        file_size = 1000
        with open(dest, "wb") as f:
            f.truncate(file_size)

        chunk_data = b"X" * 500
        mock_resp = response_mock()
        mock_resp.status_code = 206
        mock_resp.iter_content = MagicMock(return_value=[chunk_data])

        with patch.object(dl._parallel_session, "get", return_value=mock_resp):
            dl._download_range("https://cdn.gog.com/file.bin", {}, 500, 999)

        # Drain the write queue via writer loop (pipelining)
        dl._write_queue.put(None)  # Sentinel to stop writer
        dl._writer_loop()

        with open(dest, "rb") as f:
            f.seek(500)
            self.assertEqual(f.read(500), chunk_data)

        self.assertEqual(dl.downloaded_size, 500)

    def test_download_range_retries_on_failure(self):
        dest = str(self.tmp_path / "retry_test.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.RETRY_DELAY = 0  # No delay in tests

        file_size = 100
        with open(dest, "wb") as f:
            f.truncate(file_size)

        chunk_data = b"Y" * 100
        mock_resp_fail = response_mock()
        mock_resp_fail.status_code = 500
        mock_resp_fail.iter_content = MagicMock()

        mock_resp_ok = response_mock()
        mock_resp_ok.status_code = 206
        mock_resp_ok.iter_content = MagicMock(return_value=[chunk_data])

        # Fail twice, succeed on third attempt
        with patch.object(dl._parallel_session, "get", side_effect=[mock_resp_fail, mock_resp_fail, mock_resp_ok]):
            dl._download_range("https://cdn.gog.com/file.bin", {}, 0, 99)

        # Drain the write queue via writer loop (pipelining)
        dl._write_queue.put(None)  # Sentinel to stop writer
        dl._writer_loop()

        self.assertEqual(dl.downloaded_size, 100)

    def test_download_range_cancellation(self):
        dest = str(self.tmp_path / "cancel_test.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.stop_request.set()  # Pre-cancelled

        file_size = 100
        with open(dest, "wb") as f:
            f.truncate(file_size)

        mock_resp = response_mock()
        mock_resp.status_code = 206
        mock_resp.iter_content = MagicMock(return_value=[b"Z" * 100])

        with patch.object(dl._parallel_session, "get", return_value=mock_resp):
            dl._download_range("https://cdn.gog.com/file.bin", {}, 0, 99)

        # Should not have downloaded anything since cancelled
        self.assertEqual(dl.downloaded_size, 0)


class TestCancelAndStates(TestCase):
    """Test cancel and state management."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_cancel_sets_state(self):
        dest = str(self.tmp_path / "cancel.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.cancel()
        self.assertEqual(dl.state, dl.CANCELLED)

    def test_cancel_sets_stop_request(self):
        dest = str(self.tmp_path / "cancel.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.cancel()
        self.assertTrue(dl.stop_request.is_set())

    def test_cancel_removes_file(self):
        dest = str(self.tmp_path / "cancel.bin")
        with open(dest, "w") as f:
            f.write("test")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.cancel()
        self.assertFalse(os.path.isfile(dest))

    def test_on_download_completed_sets_state(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")
        dl.downloaded_size = 1000
        dl.full_size = 1000
        dl.on_download_completed()
        self.assertEqual(dl.state, dl.COMPLETED)

    def test_on_download_completed_ignores_cancelled(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")
        dl.state = dl.CANCELLED
        dl.on_download_completed()
        self.assertEqual(dl.state, dl.CANCELLED)

    def test_on_download_failed_sets_error(self):
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")
        error = Exception("test error")
        dl.on_download_failed(error)
        self.assertEqual(dl.state, dl.ERROR)
        self.assertIs(dl.error, error)


class TestInstallerFileIntegration(TestCase):
    """Test GOGDownloader integration with InstallerFile."""

    def setUp(self):
        """Ensure GTK version is required before importing InstallerFile."""
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
        except (ValueError, ImportError):
            self.skipTest("GTK 4.0 not available")

    def test_installer_file_downloader_class(self):
        """InstallerFile should expose downloader_class from file_meta."""
        from lutris.installer.installer_file import InstallerFile

        file = InstallerFile(
            "test-game",
            "test-file",
            {
                "url": "https://cdn.gog.com/file.bin",
                "filename": "file.bin",
                "downloader_class": GOGDownloader,
            },
        )
        self.assertIs(file.downloader_class, GOGDownloader)

    def test_installer_file_no_downloader_class(self):
        """InstallerFile without downloader_class should return None."""
        from lutris.installer.installer_file import InstallerFile

        file = InstallerFile(
            "test-game",
            "test-file",
            {
                "url": "https://example.com/file.bin",
                "filename": "file.bin",
            },
        )
        self.assertIsNone(file.downloader_class)

    def test_installer_file_string_meta_no_class(self):
        """InstallerFile with string meta should return None for downloader_class."""
        from lutris.installer.installer_file import InstallerFile

        file = InstallerFile(
            "test-game",
            "test-file",
            "https://example.com/file.bin",
        )
        self.assertIsNone(file.downloader_class)


class TestGOGServiceIntegration(TestCase):
    """Test that the GOG service injects GOGDownloader into InstallerFile."""

    def setUp(self):
        """Ensure GTK version is required before importing GOG service."""
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
        except (ValueError, ImportError):
            self.skipTest("GTK 4.0 not available")

    def test_gog_format_links_includes_downloader_class(self):
        """_format_links should inject GOGDownloader as downloader_class."""
        from unittest.mock import MagicMock

        from lutris.services.gog import GOGService

        service = GOGService()
        installer = MagicMock()
        installer.game_slug = "test-game"

        links = [
            {
                "filename": "setup_test_game.exe",
                "url": "https://cdn.gog.com/setup_test_game.exe",
                "alternate_filenames": [],
                "total_size": 100000,
                "id": "1",
            },
        ]

        files = service._format_links(installer, "goginstaller", links)
        self.assertEqual(len(files), 1)
        self.assertIs(files[0].downloader_class, GOGDownloader)


class TestProgressTracking(TestCase):
    """Test that progress tracking works with parallel downloads."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_downloaded_size_thread_safe(self):
        """Verify downloaded_size is correctly accumulated from multiple threads."""
        dest = str(self.tmp_path / "progress.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=4)
        dl.stop_request = threading.Event()
        dl.progress_event = threading.Event()

        # Simulate 4 workers each adding 250 bytes
        def add_bytes(amount):
            for _ in range(amount):
                with dl._download_lock:
                    dl.downloaded_size += 1

        threads = [threading.Thread(target=add_bytes, args=(250,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(dl.downloaded_size, 1000)

    def test_check_progress_returns_fraction(self):
        """check_progress should work normally with parallel downloader."""
        dl = GOGDownloader("https://cdn.gog.com/file.bin", "/tmp/test.bin")
        dl.full_size = 1000
        dl.downloaded_size = 500
        dl.state = dl.DOWNLOADING

        progress = dl.check_progress()
        self.assertAlmostEqual(progress, 0.5, delta=0.1)  # Approximately 50%


# ==================================================================
# Phase 3: Download resume tests
# ==================================================================


class TestResumeProgressCreation(TestCase):
    """Test that parallel downloads create progress files."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_fresh_download_creates_progress_file(self):
        """A parallel download should create a .progress sidecar file."""
        dest = str(self.tmp_path / "fresh.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)

        file_size = 2000
        data = b"X" * file_size

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        mock_head_resp.raise_for_status = MagicMock()

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[data[start : end + 1]])
            return resp

        dl.stop_request = threading.Event()
        dl.MIN_CHUNK_SIZE = 100

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        # Progress file should be cleaned up on success
        self.assertFalse(os.path.exists(dest + ".progress"))

    def test_progress_file_records_completed_ranges(self):
        """Ranges that finish should be persisted in the progress file."""
        dest = str(self.tmp_path / "track.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)

        file_size = 2000
        data = b"A" * 1000 + b"B" * 1000

        mock_head_resp = response_mock()
        mock_head_resp.url = "https://cdn.gog.com/file.bin"
        mock_head_resp.headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        mock_head_resp.raise_for_status = MagicMock()

        call_count = [0]

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            call_count[0] += 1
            # First range succeeds, second fails
            if start == 0:
                resp.status_code = 206
                resp.iter_content = MagicMock(return_value=[data[start : end + 1]])
            else:
                raise ConnectionError("Network down")
            return resp

        dl.stop_request = threading.Event()
        dl.MIN_CHUNK_SIZE = 100

        with patch.object(dl._parallel_session, "head", return_value=mock_head_resp):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.RETRY_ATTEMPTS = 1  # Don't retry in test
                dl.async_download()

        # Download should have failed
        self.assertEqual(dl.state, dl.ERROR)
        # But progress file should exist with completed range
        progress = DownloadProgress(dest)
        self.assertTrue(progress.load())
        # At least the first range should be recorded
        self.assertGreaterEqual(len(progress.completed_ranges), 1)


class TestResumeFromProgress(TestCase):
    """Test resuming downloads from existing progress files."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def _make_head_resp(self, url, file_size):
        resp = response_mock()
        resp.url = url
        resp.headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        resp.raise_for_status = MagicMock()
        return resp

    def test_resume_downloads_only_remaining_ranges(self):
        """Resume should only download ranges not yet completed."""
        dest = str(self.tmp_path / "resume.bin")
        file_size = 4000
        data = b"A" * 1000 + b"B" * 1000 + b"C" * 1000 + b"D" * 1000

        # Pre-create destination file (simulating a previous partial download)
        with open(dest, "wb") as f:
            f.truncate(file_size)
            # Write the first two ranges
            f.seek(0)
            f.write(data[0:1000])
            f.seek(1000)
            f.write(data[1000:2000])

        # Pre-create progress file showing ranges 0-1 complete
        progress = DownloadProgress(dest)
        all_ranges = [(0, 999), (1000, 1999), (2000, 2999), (3000, 3999)]
        progress.create("https://cdn.gog.com/file.bin", file_size, all_ranges)
        progress.mark_range_complete(0, 999)
        progress.mark_range_complete(1000, 1999)

        # Now create a downloader that should resume
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=4)
        dl.MIN_CHUNK_SIZE = 100
        dl.stop_request = threading.Event()

        downloaded_ranges = []

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            downloaded_ranges.append((start, end))
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[data[start : end + 1]])
            return resp

        mock_head = self._make_head_resp("https://cdn.gog.com/file.bin", file_size)

        with patch.object(dl._parallel_session, "head", return_value=mock_head):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        # Only ranges 2 and 3 should have been downloaded
        self.assertNotIn((0, 999), downloaded_ranges)
        self.assertNotIn((1000, 1999), downloaded_ranges)
        self.assertIn((2000, 2999), downloaded_ranges)
        self.assertIn((3000, 3999), downloaded_ranges)

        # File should be complete
        with open(dest, "rb") as f:
            result = f.read()
        self.assertEqual(result, data)

        # Progress file should be cleaned up
        self.assertFalse(os.path.exists(dest + ".progress"))

    def test_resume_credits_already_downloaded_bytes(self):
        """Resume should credit bytes from completed ranges to downloaded_size."""
        dest = str(self.tmp_path / "credit.bin")
        file_size = 2000

        with open(dest, "wb") as f:
            f.truncate(file_size)
            f.write(b"X" * 1000)

        progress = DownloadProgress(dest)
        progress.create("https://cdn.gog.com/file.bin", file_size, [(0, 999), (1000, 1999)])
        progress.mark_range_complete(0, 999)

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)
        dl.MIN_CHUNK_SIZE = 100
        dl.stop_request = threading.Event()

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[b"Y" * (end - start + 1)])
            return resp

        mock_head = self._make_head_resp("https://cdn.gog.com/file.bin", file_size)

        with patch.object(dl._parallel_session, "head", return_value=mock_head):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        # Total downloaded = 1000 (already on disk) + 1000 (newly downloaded)
        self.assertEqual(dl.downloaded_size, 2000)

    def test_resume_with_incompatible_file_size_starts_fresh(self):
        """If file size changed, progress is discarded and we start fresh."""
        dest = str(self.tmp_path / "incompat.bin")
        old_size = 3000

        with open(dest, "wb") as f:
            f.truncate(old_size)

        # Create progress with old file size
        progress = DownloadProgress(dest)
        progress.create("https://cdn.gog.com/file.bin", old_size, [(0, 2999)])
        progress.mark_range_complete(0, 2999)

        new_size = 4000  # File size changed on server
        data = b"N" * new_size

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)
        dl.MIN_CHUNK_SIZE = 100
        dl.stop_request = threading.Event()

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[data[start : end + 1]])
            return resp

        mock_head = self._make_head_resp("https://cdn.gog.com/file.bin", new_size)

        with patch.object(dl._parallel_session, "head", return_value=mock_head):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        self.assertEqual(dl.downloaded_size, new_size)

    def test_resume_with_missing_dest_starts_fresh(self):
        """If dest file is gone but progress exists, start fresh."""
        dest = str(self.tmp_path / "missing.bin")
        file_size = 2000

        # Create progress without the actual file
        progress = DownloadProgress(dest)
        progress.create("https://cdn.gog.com/file.bin", file_size, [(0, 999), (1000, 1999)])
        progress.mark_range_complete(0, 999)

        data = b"F" * file_size
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)
        dl.MIN_CHUNK_SIZE = 100
        dl.stop_request = threading.Event()

        def mock_get(url, headers=None, stream=None, timeout=None, cookies=None):
            resp = response_mock()
            rng = headers.get("Range", "")
            parts = rng.replace("bytes=", "").split("-")
            start, end = int(parts[0]), int(parts[1])
            resp.status_code = 206
            resp.iter_content = MagicMock(return_value=[data[start : end + 1]])
            return resp

        mock_head = self._make_head_resp("https://cdn.gog.com/file.bin", file_size)

        with patch.object(dl._parallel_session, "head", return_value=mock_head):
            with patch.object(dl._parallel_session, "get", side_effect=mock_get):
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        # Fresh download, should have downloaded full size
        self.assertEqual(dl.downloaded_size, file_size)

    def test_resume_skips_when_all_ranges_already_done(self):
        """If all ranges complete and file exists, skip download entirely."""
        dest = str(self.tmp_path / "skip.bin")
        file_size = 2000
        data = b"D" * file_size

        with open(dest, "wb") as f:
            f.write(data)

        progress = DownloadProgress(dest)
        progress.create("https://cdn.gog.com/file.bin", file_size, [(0, 999), (1000, 1999)])
        progress.mark_range_complete(0, 999)
        progress.mark_range_complete(1000, 1999)

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, num_workers=2)
        dl.MIN_CHUNK_SIZE = 100
        dl.stop_request = threading.Event()

        mock_head = self._make_head_resp("https://cdn.gog.com/file.bin", file_size)

        with patch.object(dl._parallel_session, "head", return_value=mock_head):
            with patch.object(dl._parallel_session, "get") as get_mock:
                dl.async_download()

        self.assertEqual(dl.state, dl.COMPLETED)
        self.assertEqual(dl.downloaded_size, file_size)
        # GET should not have been called — all ranges already done
        get_mock.assert_not_called()
        # Progress file should be cleaned up
        self.assertFalse(os.path.exists(dest + ".progress"))


class TestResumeStartMethod(TestCase):
    """Test that start() preserves files when resume is possible."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_start_preserves_file_when_progress_exists(self):
        """start() should not delete dest if resumable progress is found."""
        dest = str(self.tmp_path / "preserve.bin")
        data = b"P" * 1000

        with open(dest, "wb") as f:
            f.write(data)

        progress = DownloadProgress(dest)
        progress.create("https://cdn.gog.com/file.bin", 2000, [(0, 999), (1000, 1999)])
        progress.mark_range_complete(0, 999)

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, overwrite=True, num_workers=2)

        # Patch AsyncCall so start() doesn't actually launch a thread
        with patch("lutris.util.downloader.jobs.AsyncCall") as mock_async:
            mock_thread = MagicMock()
            mock_thread.stop_request = threading.Event()
            mock_async.return_value = mock_thread
            dl.start()

        # File should still exist
        self.assertTrue(os.path.isfile(dest))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)

    def test_start_deletes_file_when_no_progress(self):
        """start() should delete dest if no resumable progress exists."""
        dest = str(self.tmp_path / "delete.bin")
        with open(dest, "wb") as f:
            f.write(b"old data")

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest, overwrite=True, num_workers=2)

        with patch("lutris.util.downloader.jobs.AsyncCall") as mock_async:
            mock_thread = MagicMock()
            mock_thread.stop_request = threading.Event()
            mock_async.return_value = mock_thread
            dl.start()

        self.assertFalse(os.path.isfile(dest))


class TestCancelCleansProgress(TestCase):
    """Test that cancel() removes progress files."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_cancel_removes_progress_file(self):
        dest = str(self.tmp_path / "cancel.bin")
        with open(dest, "wb") as f:
            f.write(b"data")

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()

        # Simulate active progress
        dl._progress = DownloadProgress(dest)
        dl._progress.create("https://cdn.gog.com/file.bin", 1000, [(0, 999)])

        dl.cancel()

        self.assertFalse(os.path.isfile(dest))
        self.assertFalse(os.path.exists(dest + ".progress"))
        self.assertIsNone(dl._progress)

    def test_cancel_without_progress(self):
        """Cancel should work even if no progress was created."""
        dest = str(self.tmp_path / "nocancel.bin")
        with open(dest, "wb") as f:
            f.write(b"data")

        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.stop_request = threading.Event()
        dl.cancel()

        self.assertFalse(os.path.isfile(dest))


class TestCompletionCleansProgress(TestCase):
    """Test that on_download_completed() removes progress files."""

    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.addCleanup(self.tmp_dir.cleanup)

    def test_completed_removes_progress(self):
        dest = str(self.tmp_path / "done.bin")
        dl = GOGDownloader("https://cdn.gog.com/file.bin", dest)
        dl.downloaded_size = 1000
        dl.full_size = 1000

        dl._progress = DownloadProgress(dest)
        dl._progress.create("https://cdn.gog.com/file.bin", 1000, [(0, 999)])
        dl._progress.mark_range_complete(0, 999)

        dl.on_download_completed()

        self.assertEqual(dl.state, dl.COMPLETED)
        self.assertFalse(os.path.exists(dest + ".progress"))
        self.assertIsNone(dl._progress)
