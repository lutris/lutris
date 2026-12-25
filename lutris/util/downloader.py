import abc
import os
import re
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple
from urllib.parse import urlparse

import requests

from lutris import __version__
from lutris.util import jobs
from lutris.util.log import logger
from lutris.util.suspend_inhibitor import SuspendInhibitor

# `time.time` can skip ahead or even go backwards if the current
# system time is changed between invocations. Use `time.monotonic`
# so we won't have screenshots making fun of us for showing negative
# download speeds.
get_time = time.monotonic

# Default chunk size for downloads (512KB).
# Previously 8KB which caused excessive syscall overhead.
# 512KB matches heroic-gogdl and provides good throughput
# while keeping memory usage reasonable.
DEFAULT_CHUNK_SIZE = 1024 * 512  # 512KB

# Download speeds are measured over this many seconds of recent progress,
# so the speed shown follows the connection without jumping at every burst.
SPEED_WINDOW_SECONDS = 5

# This lets the screen turn off and lock on purpose, unlike the inhibitor for games.
DOWNLOAD_SUSPEND_INHIBITOR = SuspendInhibitor("Downloading files")


class TransferRateMeter:
    """Measures a transfer rate from the total bytes transferred so far, over a
    sliding window of recent samples rather than from each sample alone."""

    def __init__(self, window: float = SPEED_WINDOW_SECONDS) -> None:
        self.window = window
        self.samples: deque[tuple[float, int]] = deque()

    def reset(self) -> None:
        self.samples.clear()

    def add_sample(self, transferred_size: int, now: float | None = None) -> None:
        """Record the total bytes transferred at a point in time."""
        now = get_time() if now is None else now
        self.samples.append((now, transferred_size))
        # Keep one sample older than the window, so the window stays covered
        while len(self.samples) > 2 and now - self.samples[1][0] >= self.window:
            self.samples.popleft()

    @property
    def rate(self) -> float:
        """Bytes per second over the window, or 0 until there are two samples."""
        if len(self.samples) < 2:
            return 0
        (oldest_time, oldest_size), (newest_time, newest_size) = self.samples[0], self.samples[-1]
        elapsed_time = newest_time - oldest_time
        if elapsed_time <= 0:
            return 0
        return max(newest_size - oldest_size, 0) / elapsed_time


class DownloadStallError(Exception):
    """Raised when a download connection stalls below the speed threshold.

    Carries diagnostic information about the stall for logging and retry
    decisions.
    """

    def __init__(self, throughput: float, duration: float) -> None:
        self.throughput = throughput  # bytes/second at time of detection
        self.duration = duration  # seconds the connection was below threshold
        super().__init__("Download stalled: %.1f B/s for %.1f seconds" % (throughput, duration))


class StallMonitor:
    """Tracks throughput for a single download stream and detects stalls.

    A monitor holds a mutable throughput window (the time and byte count at
    which the current window opened). This state is *not* safe to share
    between threads: each stream — including each parallel worker in
    GOGDownloader — must use its own StallMonitor, otherwise one stream's
    byte counter pollutes another's window and produces nonsensical
    (even negative) throughput readings.
    """

    def __init__(self, low_speed_limit: int, low_speed_time: int) -> None:
        self.low_speed_limit = low_speed_limit  # bytes/second
        self.low_speed_time = low_speed_time  # seconds below threshold before triggering
        self.window_start: float | None = None  # monotonic time when speed first dropped
        self.bytes_at_window_start: int = 0  # stream bytes when the window opened

    def check(self, bytes_received_total: int) -> None:
        """Check if the stream has stalled and raise DownloadStallError if so.

        Tracks a rolling throughput window. When throughput drops below
        ``low_speed_limit`` for longer than ``low_speed_time``, raises
        DownloadStallError to trigger a retry.

        Args:
            bytes_received_total: Total bytes received so far on *this*
                stream. Must come from a counter owned by the calling
                stream, never a value shared across workers.
        """
        now = get_time()

        if self.window_start is None:
            # Not currently in a stall window — start one
            self.window_start = now
            self.bytes_at_window_start = bytes_received_total
            return

        elapsed = now - self.window_start
        if elapsed <= 0:
            return

        bytes_in_window = bytes_received_total - self.bytes_at_window_start
        throughput = bytes_in_window / elapsed

        if throughput >= self.low_speed_limit:
            # Speed is good — reset the window
            self.window_start = now
            self.bytes_at_window_start = bytes_received_total
            return

        # Speed is below threshold — check if we've exceeded the time limit
        if elapsed >= self.low_speed_time:
            raise DownloadStallError(throughput=throughput, duration=elapsed)


class RetryTracker:
    """Decides how often and how long a single download stream is retried.

    Normally we give up after a few failed attempts. But if a download that was working loses its
    connection, the network itself is probably gone for a while, for instance because the computer has
    just resumed from being suspended. A few quick attempts are not enough then, so we keep trying to
    reconnect for some time.

    Like StallMonitor, this must not be shared between streams.
    """

    RECONNECT_DELAY = 5  # seconds between attempts to reconnect

    def __init__(self, max_attempts: int, delay: float, reconnect_time: float) -> None:
        self.max_attempts = max_attempts
        self.delay = delay  # seconds between normal retries
        self.reconnect_time = reconnect_time  # seconds to wait for a lost connection to return
        self.num_failures = 0
        self.connection_lost_at: float | None = None  # monotonic, so this ignores time spent suspended

    @staticmethod
    def is_connection_error(error: Exception) -> bool:
        """True for errors that occur when the network is gone, rather than an answer from the server."""
        return isinstance(
            error,
            (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,  # the connection broke within the response
                DownloadStallError,
            ),
        )

    def get_delay(self, error: Exception, received_data: bool, has_progressed: bool) -> float | None:
        """Return the seconds to wait before the next attempt, or None to give up.

        Args:
            error: The reason the attempt failed.
            received_data: Whether the attempt received any data before it failed.
            has_progressed: Whether the attempt got us further, so the next one has less left to do.
        """
        if received_data:
            self.connection_lost_at = get_time()

        if has_progressed:
            self.num_failures = 0
            return self.delay

        if not received_data and self.connection_lost_at is not None and self.is_connection_error(error):
            if get_time() - self.connection_lost_at < self.reconnect_time:
                return self.RECONNECT_DELAY

        self.num_failures += 1
        return self.delay if self.num_failures < self.max_attempts else None


class BaseDownloader(abc.ABC):
    """Non-blocking downloader framework — the public interface.

    Do start() then check_progress() at regular intervals.
    The destination is ready when state is COMPLETED.
    Stop with cancel().

    This base owns everything that is independent of *how* the bytes are
    fetched: the state machine, progress/speed statistics, the retry loop,
    and stall-detection configuration. Concrete subclasses (SimpleDownloader,
    GOGDownloader) implement the actual transfer in async_download() and
    release any transfer-specific resources in _release_resources().
    """

    (INIT, DOWNLOADING, CANCELLED, ERROR, COMPLETED) = list(range(5))

    # Stall detection thresholds (matches lgogdownloader defaults)
    LOW_SPEED_LIMIT = 200  # bytes/second
    LOW_SPEED_TIME = 30  # seconds below threshold before triggering
    RETRY_ATTEMPTS = 3
    RETRY_DELAY = 2  # seconds between retries
    RECONNECT_TIME = 300  # seconds to wait for a lost connection to return

    def __init__(
        self,
        url: str,
        dest: str,
        overwrite: bool = False,
        referer: str | None = None,
        cookies: Any = None,
        headers: dict[str, str] | None = None,
        session: requests.Session | None = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> None:
        self.url: str = url
        self.dest: str = dest
        self.cookies = cookies
        self.headers = headers
        self.overwrite: bool = overwrite
        self.referer = referer
        self.session = session
        self.chunk_size = chunk_size
        self.stop_request = None
        self.thread = None

        # Read these after a check_progress()
        self.state = self.INIT
        self.error = None
        self.is_reconnecting = False  # True while waiting to retry after an error
        self.downloaded_size: int = 0  # Bytes
        self.full_size: int = 0  # Bytes
        self.progress_fraction: float = 0
        self.progress_percentage: float = 0
        self.average_speed = 0
        self.time_left: str = "00:00:00"  # Based on average speed
        self.speed_meter = TransferRateMeter()
        self.speed_check_time = 0
        self.time_left_check_time = 0
        self.progress_event = threading.Event()

    def __repr__(self):
        return "downloader for %s" % self.url

    @property
    def _log_name(self) -> str:
        """Identifier used in lifecycle log lines.

        Subclasses can override to surface details (e.g. GOG's worker count)
        so log-grepping for a given download mode keeps working."""
        return self.url

    def _new_stall_monitor(self) -> StallMonitor:
        """Create a fresh stall monitor for a single download stream.

        Each stream must own its monitor — see StallMonitor — so this is a
        factory rather than shared state on the downloader.
        """
        return StallMonitor(self.LOW_SPEED_LIMIT, self.LOW_SPEED_TIME)

    def _wait_to_retry(self, delay: float) -> None:
        """Wait before the next attempt, but return at once if the download is stopped."""
        self.is_reconnecting = True
        if self.stop_request:
            self.stop_request.wait(delay)
        else:
            time.sleep(delay)

    def start(self):
        """Start the download on a background thread."""
        logger.debug("⬇ %s", self._log_name)
        self.state = self.DOWNLOADING
        self.speed_meter.reset()
        self._prepare_destination()
        self.thread = jobs.AsyncCall(self._run_transfer, None)
        self.stop_request = self.thread.stop_request

    def _run_transfer(self) -> None:
        """Run the transfer on the background thread, keeping the computer awake.

        This wraps async_download() instead of being part of it, because subclasses override that
        method. The computer may suspend again however the transfer ends: done, failed or cancelled."""
        with DOWNLOAD_SUSPEND_INHIBITOR.inhibit():
            self.async_download()

    def reset(self):
        """Reset the state of the downloader"""
        self.state = self.INIT
        self.error = None
        self.is_reconnecting = False
        self.downloaded_size = 0  # Bytes
        self.full_size = 0  # Bytes
        self.progress_fraction = 0
        self.progress_percentage = 0
        self.average_speed = 0
        self.time_left = "00:00:00"  # Based on average speed
        self.speed_meter.reset()
        self.speed_check_time = 0
        self.time_left_check_time = 0

    def check_progress(self, blocking=False):
        """Append last downloaded chunk to dest file and store stats.

        blocking: if true and still downloading, block until some progress is made.
        :return: progress (between 0.0 and 1.0)"""
        if blocking and self.state in [self.INIT, self.DOWNLOADING]:
            self.progress_event.wait()
            self.progress_event.clear()

        if self.state not in [self.CANCELLED, self.ERROR]:
            self.get_stats()
        return self.progress_fraction

    def join(self, progress_callback: Callable[["BaseDownloader"], None] | None = None) -> bool:
        """Blocks waiting for the download to complete.

        'progress_callback' is invoked repeatedly as the download
        proceeds, if given, and is passed the downloader itself.

        Returns True on success, False if cancelled."""
        while self.state == self.DOWNLOADING:
            self.check_progress(blocking=True)
            if progress_callback:
                progress_callback(self)

        if self.error:
            raise self.error
        return self.state == self.COMPLETED

    def cancel(self):
        """Request download stop and remove destination file."""
        logger.debug("❌ %s", self._log_name)
        self.state = self.CANCELLED
        try:
            if self.stop_request:
                self.stop_request.set()
            self._release_resources()
            # The user gave up on this download — drop any resumable state too.
            self._discard_persistent_state()
            if os.path.isfile(self.dest):
                os.remove(self.dest)
        finally:
            self.progress_event.set()  # wake join(), even if cleanup failed

    # ------------------------------------------------------------------
    # Transfer hooks — implemented by concrete downloaders
    # ------------------------------------------------------------------

    @abc.abstractmethod
    def _prepare_destination(self) -> None:
        """Prepare the destination before the transfer thread starts.

        Called on the calling thread from start(). Subclasses set up whatever
        the transfer needs (e.g. opening the output file)."""

    @abc.abstractmethod
    def async_download(self) -> None:
        """Run the transfer to completion on the background thread.

        Implementations must drive the download, then call
        on_download_completed() on success or on_download_failed() on error."""

    def _release_resources(self) -> None:  # noqa: B027
        """Release transient transfer resources (e.g. an open file handle).

        Called on every terminal path — completion, failure, and cancel. The
        default does nothing; subclasses override when they hold resources."""

    def _discard_persistent_state(self) -> None:  # noqa: B027
        """Drop on-disk state that would let the download resume later.

        Called only on completion and cancel — NOT on failure, where the state
        is deliberately kept so the next attempt can resume. The default does
        nothing; subclasses with resumable progress override it."""

    def on_download_failed(self, error: Exception):
        # Cancelling closes the file, which can result in an
        # error. If so, we just remain cancelled.
        if self.state != self.CANCELLED:
            self.error = error
            self.state = self.ERROR
        # Keep any resumable progress: the next attempt should resume, not
        # restart. Only release the transient handles.
        try:
            self._release_resources()
        finally:
            self.progress_event.set()  # wake join(), so it can raise the error

    def on_download_completed(self):
        if self.state == self.CANCELLED:
            return

        logger.debug("Finished downloading %s", self._log_name)
        if not self.downloaded_size:
            logger.warning("Downloaded file is empty")

        if not self.full_size:
            self.progress_fraction = 1.0
            self.progress_percentage = 100
        # Closing the destination flushes buffered writes. Once join() sees
        # COMPLETED, the caller can immediately start extracting the file.
        self._release_resources()
        # Download is complete — the resumable state is no longer needed.
        self._discard_persistent_state()
        if self.state != self.CANCELLED:
            self.state = self.COMPLETED
        self.progress_event.set()  # wake join(), so it sees the download is done

    def get_stats(self):
        """Calculate and store download stats."""
        self.average_speed = self.get_speed()
        self.time_left = self.get_average_time_left()

        if self.full_size:
            self.progress_fraction = float(self.downloaded_size) / float(self.full_size)
            self.progress_percentage = self.progress_fraction * 100

    def get_speed(self):
        """Return the download speed over the last few seconds."""
        self.speed_meter.add_sample(self.downloaded_size)
        if get_time() - self.speed_check_time < 1:  # Minimum delay
            return self.average_speed
        self.speed_check_time = get_time()
        return self.speed_meter.rate

    def get_average_time_left(self) -> str:
        """Return average download time left as string."""
        if not self.full_size:
            return "???"

        elapsed_time = get_time() - self.time_left_check_time
        if elapsed_time < 1:  # Minimum delay
            return self.time_left

        if not self.average_speed:
            return self.time_left

        average_time_left = (self.full_size - self.downloaded_size) / self.average_speed
        minutes, seconds = divmod(average_time_left, 60)
        hours, minutes = divmod(minutes, 60)
        self.time_left_check_time = get_time()
        return "%d:%02d:%02d" % (hours, minutes, seconds)


class ResumeInfo(NamedTuple):
    """Identifies the version of a file we have a part of, so we only add to it from the same version."""

    full_size: int
    etag: str | None
    last_modified: str | None

    @classmethod
    def from_response(cls, response: requests.Response) -> "ResumeInfo | None":
        """Return the info for a response with a complete file, or None if we can't resume it."""
        full_size = int(response.headers.get("Content-Length", "").strip() or 0)
        # With a content encoding, the data is decompressed as we receive it, so the size
        # we have does not tell us where to continue. We need the full size to verify the result.
        if not full_size or response.headers.get("Content-Encoding"):
            return None
        return cls(full_size, response.headers.get("ETag"), response.headers.get("Last-Modified"))

    def is_continued_by(self, response: requests.Response, offset: int) -> bool:
        """True if the response has the rest of the same file, starting at the offset."""
        if response.status_code != 206 or response.headers.get("Content-Encoding"):
            return False
        content_range = re.match(r"bytes (\d+)-\d+/(\d+)$", response.headers.get("Content-Range", "").strip())
        if not content_range or (int(content_range[1]), int(content_range[2])) != (offset, self.full_size):
            return False
        for expected, header in ((self.etag, "ETag"), (self.last_modified, "Last-Modified")):
            actual = response.headers.get(header)
            if expected and actual and expected != actual:
                return False
        return True


class SimpleDownloader(BaseDownloader):
    """Single-connection downloader: fetches the whole file in one stream.

    After an interruption, this continues where it left off if the server supports it. That also works
    when start() is called again after a failure."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.file_pointer = None
        self._received_data = False  # during the current attempt
        # Set while the destination holds the start of a file that we may be able to continue
        self._resume_info: ResumeInfo | None = None

    def _prepare_destination(self) -> None:
        if self.overwrite and not self._resume_info and os.path.isfile(self.dest):
            os.remove(self.dest)
        self._open_destination()

    def _open_destination(self) -> None:
        """Open the destination to continue what is there if we can, or else to start over."""
        size = os.path.getsize(self.dest) if self._resume_info and os.path.isfile(self.dest) else 0
        if not self._resume_info or size > self._resume_info.full_size:
            size = 0
        self.file_pointer = open(self.dest, "ab" if size else "wb")  # pylint: disable=consider-using-with
        self.downloaded_size = size

    def _start_over(self) -> None:
        """Drop what we have, because the server won't let us continue it."""
        logger.info("Can't resume the download of %s, starting over", self.url)
        self._resume_info = None
        self.downloaded_size = 0
        if self.file_pointer:
            self.file_pointer.truncate(0)  # it is in append mode, so writing continues at the start

    def async_download(self) -> None:
        """Run the single-stream transfer with stall detection and retries.

        What has been downloaded is kept between attempts if the server lets us continue from there.
        See RetryTracker for how long we keep trying. Non-retryable errors (other non-2xx statuses,
        such as 404 or 403) fail immediately.
        """
        retries = RetryTracker(self.RETRY_ATTEMPTS, self.RETRY_DELAY, self.RECONNECT_TIME)
        furthest_size = self.downloaded_size
        while True:
            self._received_data = False
            try:
                self._do_download()
                self.on_download_completed()
                return  # Success
            except Exception as ex:
                error = ex

            if self.stop_request and self.stop_request.is_set():
                self.on_download_failed(error)
                return
            if isinstance(error, requests.HTTPError) and not self._is_retryable_http_error(error):
                # Non-retryable (4xx client errors like 404, 403)
                logger.error("Non-retryable HTTP error: %s", error)
                self.on_download_failed(error)
                return

            # Only count getting further than ever before as progress. If we had to start over, we could
            # otherwise lose the connection at the same place forever.
            has_progressed = self._resume_info is not None and self.downloaded_size > furthest_size
            furthest_size = max(furthest_size, self.downloaded_size)
            delay = retries.get_delay(error, self._received_data, has_progressed)
            if delay is None:
                logger.error("Download failed, giving up: %s", error, exc_info=error)
                self.on_download_failed(error)
                return

            logger.warning("Download error: %s — retrying in %ds", error, delay)
            self._wait_to_retry(delay)
            if self.state == self.CANCELLED:
                return
            try:
                self._prepare_retry()
            except Exception as ex:
                self.on_download_failed(ex)
                return

    @staticmethod
    def _is_retryable_http_error(error: requests.HTTPError) -> bool:
        """Check if an HTTP error is transient and worth retrying.

        Retries on server errors (5xx and non-standard codes above that, like
        GitHub's 618), timeouts (408), and rate limits (429).
        Client errors like 404, 403 are not retried.
        """
        if error.response is None:
            return True  # No response means connection-level failure
        status = error.response.status_code
        return status >= 500 or status in (408, 429)

    def _do_download(self) -> None:
        """Perform a single download attempt with stall detection."""
        if urlparse(self.url).scheme == "file":
            # Installer scripts can name local files, which become 'file:' URLs;
            # requests has no adapter for that scheme, but urlopen does, and it
            # decodes the URL into a path for us.
            with urllib.request.urlopen(self.url, timeout=30) as local_file:
                self.full_size = int(local_file.headers.get("Content-Length") or 0)
                self._write_chunks(iter(lambda: local_file.read(self.chunk_size), b""))
            return

        headers = requests.utils.default_headers()
        headers["User-Agent"] = "Lutris/%s" % __version__
        if self.referer:
            headers["Referer"] = self.referer
        if self.headers:
            for key, value in self.headers.items():
                headers[key] = value

        offset = self.downloaded_size
        if self._resume_info and offset:
            self.full_size = self._resume_info.full_size
            if offset == self.full_size:
                return  # We were interrupted after the last byte
            headers["Range"] = "bytes=%d-" % offset
            headers["Accept-Encoding"] = "identity"

        # Use provided session for connection pooling, or fall back to plain requests
        requester = self.session if self.session else requests
        # Close the response however we leave this block: cancelling and stalling both
        # abandon the stream part-read, which holds the connection out of the pool.
        with requester.get(self.url, headers=headers, stream=True, timeout=30, cookies=self.cookies) as response:
            if self._resume_info and offset:
                if self._resume_info.is_continued_by(response, offset):
                    logger.info("Resuming the download of %s at %d bytes", self.url, offset)
                    self._write_chunks(response.iter_content(chunk_size=self.chunk_size))
                    self._check_complete()
                    return
                if response.status_code in (200, 206, 416):
                    self._start_over()
                if response.status_code in (206, 416):
                    # This has no usable data, so ask again for the whole file. As we have
                    # nothing to resume any more, we can't get here a second time.
                    response.close()
                    self._do_download()
                    return

            if response.status_code != 200:
                logger.info("%s returned a %s error", self.url, response.status_code)
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                # raise_for_status() lets anything outside 400-599 through, like the 618 GitHub's CDN can send
                raise requests.HTTPError("%s returned a %s error" % (self.url, response.status_code), response=response)
            self.full_size = int(response.headers.get("Content-Length", "").strip() or 0)
            self._resume_info = ResumeInfo.from_response(response)
            self._write_chunks(response.iter_content(chunk_size=self.chunk_size))
            self._check_complete()

    def _check_complete(self) -> None:
        """Raise an error if the connection was closed early; not every version of urllib3 does that."""
        if self.stop_request and self.stop_request.is_set():
            return
        if self._resume_info and self.downloaded_size < self._resume_info.full_size:
            raise requests.ConnectionError(
                "Connection closed after %d of %d bytes" % (self.downloaded_size, self._resume_info.full_size)
            )

    def _write_chunks(self, chunks: Iterable[bytes]) -> None:
        """Write a stream of chunks to the destination, tracking progress."""
        self.progress_event.set()

        # A fresh stall monitor per attempt — see StallMonitor.
        stall_monitor = self._new_stall_monitor()
        stream_bytes = 0

        for chunk in chunks:
            if not self.file_pointer:
                break
            if self.stop_request and self.stop_request.is_set():
                break
            if chunk:
                self._received_data = True
                self.is_reconnecting = False
                stream_bytes += len(chunk)
                self.downloaded_size += len(chunk)
                self.file_pointer.write(chunk)
                stall_monitor.check(stream_bytes)
            self.progress_event.set()

    def _prepare_retry(self) -> None:
        """Reopen the file for a retry attempt, keeping what we can."""
        self._close_destination()
        self._open_destination()

    def _close_destination(self) -> None:
        if self.file_pointer:
            try:
                self.file_pointer.close()
            except Exception:
                self._resume_info = None  # Some data was not written, so don't build on this file
                raise

    def _release_resources(self) -> None:
        self._close_destination()
        self.file_pointer = None

    def _discard_persistent_state(self) -> None:
        self._resume_info = None
