"""Multi-connection parallel downloader for GOG game files.

Uses HTTP Range requests to download different byte ranges of a file
simultaneously across multiple threads, significantly improving download
speeds for large GOG installer files.

This downloader shares the BaseDownloader public interface with
SimpleDownloader, maintaining API compatibility with DownloadProgressBox and
DownloadCollectionProgressBox.
"""

import os
import queue
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests
from requests.adapters import HTTPAdapter

from lutris import __version__
from lutris.util.download_progress import DownloadProgress
from lutris.util.downloader import DEFAULT_CHUNK_SIZE, BaseDownloader, DownloadStallError, RetryTracker
from lutris.util.log import logger


class GOGDownloader(BaseDownloader):
    """Multi-connection parallel downloader optimized for GOG CDN downloads.

    Downloads large files using multiple simultaneous HTTP Range requests,
    each writing to a different region of the output file. Falls back to
    single-stream download if the server doesn't support Range requests
    or the file is too small to benefit from parallelism.

    Shares the BaseDownloader public interface with SimpleDownloader so it
    works seamlessly with DownloadProgressBox and DownloadCollectionProgressBox.
    """

    DEFAULT_WORKERS = 4
    MIN_CHUNK_SIZE = 5 * 1024 * 1024  # 5MB minimum per worker
    RETRY_ATTEMPTS = 3
    RETRY_DELAY = 2  # seconds between retries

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
        num_workers: int = DEFAULT_WORKERS,
    ) -> None:
        super().__init__(
            url=url,
            dest=dest,
            overwrite=overwrite,
            referer=referer,
            cookies=cookies,
            headers=headers,
            session=session,
            chunk_size=chunk_size,
        )
        self.num_workers = max(1, num_workers)
        self._download_lock = threading.Lock()
        self._progress: DownloadProgress | None = None
        # Pipelining: bounded queue decouples download I/O from disk writes
        self._write_queue: queue.Queue = queue.Queue(maxsize=64)
        # The offset up to which each range has been written, by the start of the range
        self._written_offsets: dict[int, int] = {}
        self._writer_error: Exception | None = None
        self._writer_error_event = threading.Event()
        self._parallel_session = self._build_session()

    def _build_session(self) -> requests.Session:
        """Return a dedicated session with connection pooling sized for our workers."""
        session = requests.Session()
        adapter = HTTPAdapter(pool_maxsize=self.num_workers + 2)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        session.headers["User-Agent"] = "Lutris/%s" % __version__
        return session

    def _release_resources(self) -> None:
        """Drop the connections our session has pooled.

        What this releases is sockets, not the session object: a finished transfer
        leaves up to pool_maxsize keep-alive connections parked in the pool, and the
        downloader outlives its download, since InstallerFile caches the instance for
        the length of the install. Without this, every completed part of a multi-part
        GOG game would sit on idle CDN connections until the installer window closed.

        The session is rebuilt rather than closed-and-discarded because this hook also
        runs on failure, and the retry button restarts this same instance. A fresh
        session opens nothing until its first request, so keeping the attribute valid
        costs an allocation and saves a None check at every call site.
        """
        self._parallel_session.close()
        self._parallel_session = self._build_session()

    def __repr__(self):
        return "GOG parallel downloader (%d workers) for %s" % (self.num_workers, self.url)

    @property
    def _log_name(self) -> str:
        return "GOG parallel (%d workers): %s" % (self.num_workers, self.url)

    def _prepare_destination(self) -> None:
        """Detect resumable progress, or clear stale files for a fresh start.

        If a previous download was interrupted (hibernate, crash, network
        error), the progress file and partial destination file are detected so
        async_download() can resume from the last completed byte ranges
        instead of starting over.
        """
        # Check for resumable progress before deleting anything
        can_resume = False
        if os.path.isfile(self.dest):
            progress = DownloadProgress(self.dest)
            if progress.load() and progress.get_remaining_ranges():
                can_resume = True
                logger.info(
                    "GOG download: found resumable progress for %s "
                    "(%d/%d ranges complete, %d bytes already downloaded)",
                    os.path.basename(self.dest),
                    len(progress.completed_ranges),
                    len(progress.total_ranges),
                    progress.get_completed_size(),
                )

        if not can_resume and self.overwrite and os.path.isfile(self.dest):
            os.remove(self.dest)
            # Also clean stale progress files
            progress_path = DownloadProgress.progress_path_for(self.dest)
            if os.path.isfile(progress_path):
                os.remove(progress_path)

    def _discard_persistent_state(self) -> None:
        """Remove the progress sidecar file.

        Workers manage their own file I/O, so there is no shared file handle to
        release. The progress file is resumable state, so the base only calls
        this on completion and cancel — on failure it is kept for the next
        attempt to resume from."""
        if self._progress:
            self._progress.cleanup()
            self._progress = None

    def _build_request_headers(self) -> dict[str, str]:
        """Build HTTP headers for download requests."""
        headers: dict[str, str] = dict(requests.utils.default_headers())
        headers["User-Agent"] = "Lutris/%s" % __version__
        if self.referer:
            headers["Referer"] = self.referer
        if self.headers:
            headers.update(self.headers)
        return headers

    def _calculate_ranges(self, file_size: int) -> list[tuple[int, int]]:
        """Split file into byte ranges for parallel download.

        Returns a list of (start, end) tuples representing inclusive byte ranges.
        """
        chunk_size = file_size // self.num_workers
        ranges = []
        for i in range(self.num_workers):
            start = i * chunk_size
            end = file_size - 1 if i == self.num_workers - 1 else (i + 1) * chunk_size - 1
            ranges.append((start, end))
        return ranges

    def _writer_loop(self) -> None:
        """Dedicated writer thread: dequeues chunks and writes to disk.

        Consumes (offset, data, range_start, range_end) tuples from the
        write queue. A None sentinel signals the writer to exit.

        All disk I/O and progress tracking happens here, keeping download
        workers free from disk latency.
        """
        try:
            with open(self.dest, "r+b") as f:
                while True:
                    try:
                        item = self._write_queue.get(timeout=0.5)
                    except queue.Empty:
                        continue

                    if item is None:
                        # Sentinel — all downloads complete
                        break

                    offset, data, range_start, range_end = item
                    f.seek(offset)
                    f.write(data)
                    self._written_offsets[range_start] = offset + len(data)
                    self.is_reconnecting = False
                    with self._download_lock:
                        self.downloaded_size += len(data)
                    self.progress_event.set()

                    # If this write completes a range, mark it in progress file
                    if range_end is not None and offset + len(data) >= range_end + 1:
                        if self._progress:
                            self._progress.mark_range_complete(range_start, range_end)
        except Exception as ex:
            logger.error("Writer thread failed: %s", ex)
            self._writer_error = ex
            self._writer_error_event.set()

    def async_download(self):
        """Execute multi-connection parallel download with resume support.

        On each invocation the method:
        1. Probes the server for the final URL, file size, and Range support.
        2. Checks for an existing ``.progress`` file alongside the
           destination.  If one is found and the file size matches, the
           download resumes from only the remaining byte ranges.
        3. Pre-allocates (or reuses) the destination file and launches
           parallel workers for the outstanding ranges.
        4. On success the progress file is removed.  On failure or
           interruption (hibernate, crash) the progress file and partial
           destination are preserved for the next attempt.
        """
        try:
            headers = self._build_request_headers()

            # Step 1: Resolve URL (follow redirects) and check capabilities
            final_url, file_size, supports_range = self._probe_server(headers)
            self.full_size = file_size

            # Fall back to single-stream if Range not supported or file too small
            if not supports_range or file_size < self.MIN_CHUNK_SIZE * 2:
                logger.info(
                    "GOG download: falling back to single-stream (range=%s, size=%d bytes)",
                    supports_range,
                    file_size,
                )
                self._single_stream_download(final_url, headers)
                return

            self.progress_event.set()  # Signal that size is known

            # Step 2: Check for resumable progress
            self._progress = DownloadProgress(self.dest)
            ranges_to_download = None

            if self._progress.load() and self._progress.is_compatible(file_size):
                remaining = self._progress.get_remaining_ranges()
                if remaining:
                    already_done = self._progress.get_completed_size()
                    logger.info(
                        "GOG download: resuming — %d/%d ranges done, %d bytes already on disk, %d bytes remaining",
                        len(self._progress.completed_ranges),
                        len(self._progress.total_ranges),
                        already_done,
                        file_size - already_done,
                    )
                    # Credit previously-downloaded bytes to progress tracking
                    with self._download_lock:
                        self.downloaded_size = already_done
                    ranges_to_download = remaining
                else:
                    # All ranges already complete — verify file exists & size
                    if os.path.isfile(self.dest) and os.path.getsize(self.dest) == file_size:
                        logger.info(
                            "GOG download: all ranges already complete, skipping download of %s",
                            os.path.basename(self.dest),
                        )
                        with self._download_lock:
                            self.downloaded_size = file_size
                        self.on_download_completed()
                        return

            # Step 3: Compute ranges (fresh or from progress)
            if ranges_to_download is None:
                # Fresh download — pre-allocate output file
                with open(self.dest, "wb") as f:
                    f.truncate(file_size)
                all_ranges = self._calculate_ranges(file_size)
                self._progress.create(final_url, file_size, all_ranges)
                ranges_to_download = all_ranges
            else:
                # Resuming — verify dest file exists and has correct size
                if not os.path.isfile(self.dest) or os.path.getsize(self.dest) != file_size:
                    logger.warning("GOG download: dest file missing or wrong size during resume, starting fresh")
                    with open(self.dest, "wb") as f:
                        f.truncate(file_size)
                    all_ranges = self._calculate_ranges(file_size)
                    self._progress.create(final_url, file_size, all_ranges)
                    ranges_to_download = all_ranges
                    with self._download_lock:
                        self.downloaded_size = 0

            total_remaining = sum(e - s + 1 for s, e in ranges_to_download)
            logger.info(
                "GOG parallel download: %d workers, %d ranges to download, %d MB remaining of %d MB total",
                self.num_workers,
                len(ranges_to_download),
                total_remaining // (1024 * 1024),
                file_size // (1024 * 1024),
            )

            # Step 4: Download chunks in parallel with pipelined writes
            # Reset writer error state
            self._writer_error = None
            self._writer_error_event.clear()
            # A failed attempt can leave chunks in the queue, so don't reuse it
            self._write_queue = queue.Queue(maxsize=64)
            self._written_offsets = {}

            # Start dedicated writer thread
            writer_thread = threading.Thread(target=self._writer_loop, name="GOGDownloader-writer", daemon=True)
            writer_thread.start()

            errors = []
            try:
                with ThreadPoolExecutor(max_workers=self.num_workers) as executor:
                    future_to_range = {}
                    for start, end in ranges_to_download:
                        future = executor.submit(self._download_range, final_url, headers, start, end)
                        future_to_range[future] = (start, end)

                    for future in as_completed(future_to_range):
                        try:
                            future.result()
                        except Exception as ex:
                            rng = future_to_range[future]
                            logger.error("Worker failed for range %d-%d: %s", rng[0], rng[1], ex)
                            errors.append(ex)
                            # Signal other workers to stop
                            if self.stop_request:
                                self.stop_request.set()
            finally:
                # Signal writer thread to exit and wait for it
                self._write_queue.put(None)
                writer_thread.join(timeout=30)

            # Keep the finished part of the ranges that failed, so that a later attempt can resume
            # there. A range can be several GB. After a writer error, we can't tell what is really on
            # the disk, as the last writes may have been buffered.
            is_written = not self._writer_error and not writer_thread.is_alive()
            if errors and is_written and self._progress and self.state != self.CANCELLED:
                for start, end in ranges_to_download:
                    self._progress.split_range(start, end, self._written_offsets.get(start, start))

            # Check for writer errors
            if self._writer_error:
                raise self._writer_error

            if errors:
                raise errors[0]

            self.on_download_completed()
        except Exception as ex:
            logger.exception("GOG parallel download failed: %s", ex)
            self.on_download_failed(ex)

    def _probe_server(self, headers: dict) -> tuple[str, int, bool]:
        """Probe the server to determine final URL, file size, and Range support.

        Uses a HEAD request to follow redirects (e.g., GOG API → CDN URL),
        get Content-Length, and check Accept-Ranges header.

        Returns:
            Tuple of (final_url, file_size, supports_range)
        """
        resp = self._parallel_session.head(
            self.url, headers=headers, allow_redirects=True, timeout=30, cookies=self.cookies
        )
        resp.raise_for_status()

        final_url = resp.url
        file_size = int(resp.headers.get("Content-Length", 0))
        accept_ranges = resp.headers.get("Accept-Ranges", "")
        supports_range = "bytes" in accept_ranges.lower()

        # Some servers don't advertise Accept-Ranges but still support it.
        # If we got a Content-Length, try a small Range request to verify.
        if file_size and not supports_range:
            supports_range = self._test_range_support(final_url, headers)

        logger.debug(
            "GOG probe: url=%s, size=%d, range=%s",
            final_url[:80],
            file_size,
            supports_range,
        )
        return final_url, file_size, supports_range

    def _test_range_support(self, url: str, headers: dict) -> bool:
        """Test if server actually supports Range requests with a small probe."""
        try:
            test_headers = dict(headers)
            test_headers["Range"] = "bytes=0-0"
            with self._parallel_session.get(
                url, headers=test_headers, stream=True, timeout=10, cookies=self.cookies
            ) as resp:
                return resp.status_code == 206
        except Exception:
            return False

    def _download_range(self, url: str, headers: dict, start: int, end: int) -> None:
        """Download a specific byte range and enqueue data for the writer thread.

        Each worker downloads its assigned byte range and puts chunks into
        the write queue for the dedicated writer thread. Workers never
        perform file I/O directly, keeping them free from disk latency.

        After an error, this continues with the first byte it did not receive.
        See RetryTracker for how long we keep trying.
        """
        retries = RetryTracker(self.RETRY_ATTEMPTS, self.RETRY_DELAY, self.RECONNECT_TIME)
        current_offset = start
        while True:
            attempt_start = current_offset
            try:
                range_headers = dict(headers)
                range_headers["Range"] = "bytes=%d-%d" % (current_offset, end)

                # Close the stream however we leave this block. Cancelling, a writer
                # failure and a stall all abandon it part-read, and with a pool only
                # num_workers + 2 deep, a retried worker would otherwise starve the
                # ones still running.
                with self._parallel_session.get(
                    url,
                    headers=range_headers,
                    stream=True,
                    timeout=30,
                    cookies=self.cookies,
                ) as response:
                    if response.status_code not in (200, 206):
                        raise requests.HTTPError(
                            "HTTP %d for range %d-%d" % (response.status_code, current_offset, end),
                            response=response,
                        )

                    # If server returned 200 (ignoring Range), only write our portion
                    if response.status_code == 200:
                        logger.warning(
                            "Server ignored Range header, reading full response for range %d-%d",
                            current_offset,
                            end,
                        )
                        for data in self._iter_range_of_full_response(response, current_offset, end):
                            self._enqueue(current_offset, data, start, end)
                            current_offset += len(data)
                        self._check_range_complete(current_offset, end)
                        return

                    # Normal 206 Partial Content response — enqueue for writer.
                    # Each worker keeps its own stall monitor: the shared
                    # instance-level window would be clobbered by sibling
                    # workers feeding their own byte counters into it.
                    stall_monitor = self._new_stall_monitor()
                    stream_bytes = 0

                    for chunk in response.iter_content(chunk_size=self.chunk_size):
                        if self.stop_request and self.stop_request.is_set():
                            return
                        if self._writer_error_event.is_set():
                            return  # Writer failed, stop downloading
                        if chunk:
                            stream_bytes += len(chunk)
                            self._enqueue(current_offset, chunk, start, end)
                            current_offset += len(chunk)
                            stall_monitor.check(stream_bytes)

                    self._check_range_complete(current_offset, end)
                    return  # Success

            except Exception as ex:
                if self.stop_request and self.stop_request.is_set():
                    return  # Cancelled, don't retry
                has_progressed = current_offset > attempt_start
                delay = retries.get_delay(ex, received_data=has_progressed, has_progressed=has_progressed)
                if delay is None:
                    raise
                logger.warning("GOG range %d-%d failed: %s, retrying in %ds...", current_offset, end, ex, delay)
                self._wait_to_retry(delay)
                if self.stop_request and self.stop_request.is_set():
                    return

    def _enqueue(self, offset: int, data: bytes, range_start: int, range_end: int) -> None:
        """Hand data to the writer thread. The last chunk of a range is marked, so
        the writer knows when to record the range as complete."""
        is_last = offset + len(data) > range_end
        self._write_queue.put((offset, data, range_start, range_end if is_last else None))

    def _check_range_complete(self, next_offset: int, end: int) -> None:
        """Raise an error if the connection was closed early; not every version of urllib3 does that."""
        if self._writer_error_event.is_set() or (self.stop_request and self.stop_request.is_set()):
            return
        if next_offset <= end:
            raise requests.ConnectionError("Connection closed before byte %d of a range up to %d" % (next_offset, end))

    def _iter_range_of_full_response(self, response: requests.Response, start: int, end: int) -> Iterator[bytes]:
        """Handle the case where server returns 200 instead of 206.

        Read the full response but only yield our byte range portion.
        This is a fallback for non-compliant servers.
        """
        bytes_read = 0
        yielded_bytes = 0
        stall_monitor = self._new_stall_monitor()

        for chunk in response.iter_content(chunk_size=self.chunk_size):
            if self.stop_request and self.stop_request.is_set():
                return
            if self._writer_error_event.is_set():
                return
            if not chunk:
                continue

            # Only write the portion that falls within our range
            chunk_start = bytes_read
            chunk_end = bytes_read + len(chunk)

            if chunk_end <= start:
                # Before our range, skip
                bytes_read += len(chunk)
                continue
            elif chunk_start >= end + 1:
                # Past our range, done
                break
            else:
                # Calculate the slice of this chunk we need
                slice_start = max(0, start - chunk_start)
                slice_end = min(len(chunk), end + 1 - chunk_start)
                data = chunk[slice_start:slice_end]
                yielded_bytes += len(data)
                yield data
                stall_monitor.check(yielded_bytes)

            bytes_read += len(chunk)
            if bytes_read >= end + 1:
                break

    def _single_stream_download(self, url: str, headers: dict) -> None:
        """Fallback single-stream download when Range requests aren't supported
        or the file is small, so each retry starts over.
        """
        retries = RetryTracker(self.RETRY_ATTEMPTS, self.RETRY_DELAY, self.RECONNECT_TIME)
        while True:
            try:
                self._transfer_single_stream(url, headers)
                break
            except (requests.RequestException, DownloadStallError) as ex:
                if self.stop_request and self.stop_request.is_set():
                    raise
                delay = retries.get_delay(ex, received_data=self.downloaded_size > 0, has_progressed=False)
                if delay is None:
                    raise
                logger.warning("GOG download failed: %s, retrying in %ds...", ex, delay)
                self._wait_to_retry(delay)
                if self.stop_request and self.stop_request.is_set():
                    raise

        self.on_download_completed()

    def _transfer_single_stream(self, url: str, headers: dict) -> None:
        """Download the whole file in one attempt, using the parallel session for connection pooling."""
        self.downloaded_size = 0
        stall_monitor = self._new_stall_monitor()
        with self._parallel_session.get(
            url, headers=headers, stream=True, timeout=30, cookies=self.cookies
        ) as response:
            response.raise_for_status()
            self.full_size = int(response.headers.get("Content-Length", "").strip() or 0)
            self.progress_event.set()

            with open(self.dest, "wb") as f:
                for chunk in response.iter_content(chunk_size=self.chunk_size):
                    if self.stop_request and self.stop_request.is_set():
                        break
                    if chunk:
                        self.is_reconnecting = False
                        self.downloaded_size += len(chunk)
                        f.write(chunk)
                        stall_monitor.check(self.downloaded_size)
                    self.progress_event.set()

        # Not every version of urllib3 raises an error if the connection is closed early
        is_stopped = self.stop_request and self.stop_request.is_set()
        if not is_stopped and self.full_size and not response.headers.get("Content-Encoding"):
            self._check_range_complete(self.downloaded_size, self.full_size - 1)
