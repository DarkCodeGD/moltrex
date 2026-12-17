# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP engine: multi-connection, resumable, crash-safe downloads (D4, D5).

One download, start to finish:

1. **Probe.** The first connection asks for `Range: bytes=<first missing byte>-`. A 206 reply
   proves resuming works and gives the size. A 200 reply means the server ignores Range: the
   download continues over that one connection, and restarting is the only recovery. Nothing is
   wasted, because the probe connection keeps streaming as the first segment.
2. **Fan out.** The other connections (`connections.per_download`, default 8) each take half
   of the biggest stretch left (see `segments.py`). A connection that finishes early takes
   work again, so the slowest mirror never holds up the end of the download.
3. **Write.** Each connection writes its own region of one preallocated `<name>.<job>.part`
   file. Writes go through a small disk thread pool: a slow USB stick can block a write for
   seconds, and on the event loop that would freeze every download and the UI (golden rule 2).
4. **Checkpoint** every few seconds: fsync first, then report the segment cursors. A checkpoint
   therefore never claims bytes a power cut could lose; otherwise a resumed file would hide a
   hole of zeros (golden rule 3).
5. **Finish.** The last fsync, then a move to the final name that never overwrites an existing
   file (`name (1).ext`; see `naming.py`, which also decides the name).

A dropped connection reconnects just its segment, up to `RECONNECTS` times. After that the
whole download fails with a retryable error and the scheduler's backoff takes over, resuming
from the checkpoint. Pause is cancellation (D5): every connection stops, the checkpoint is
written on the way out, and the next `download()` call picks up from it.

Responses are never decompressed (`auto_decompress=False`, `Accept-Encoding: identity`): a
`.tar.gz` served with `Content-Encoding: gzip` must be saved byte for byte, and byte ranges
only line up on the raw bytes.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlsplit

import aiohttp
from aiohttp import hdrs
from aiohttp.abc import AbstractResolver
from aiohttp_socks import ProxyError
from yarl import URL

from moltrex import __version__
from moltrex.backends.http import auth, naming, redirects
from moltrex.backends.http.checkpoint import Checkpoint
from moltrex.backends.http.errors import (
    BUSY,
    changed_on_server,
    disk_error,
    http_error,
    internal,
    link_expired,
    network_error,
    proxy_refused,
    retry_after,
)
from moltrex.backends.http.proxy import PROXY_TRANSIENT, Route, SystemProxy, route_for
from moltrex.backends.http.segments import Segment, SegmentPlan
from moltrex.core.clock import Clock, SystemClock
from moltrex.core.downloader import (
    Capabilities,
    DownloadError,
    DownloadEvents,
    DownloadResult,
    DownloadTask,
    keep_finished_result,
)
from moltrex.core.failures import ErrorKind
from moltrex.core.filenames import sanitise
from moltrex.core.job import JobError
from moltrex.core.limits import HostLimiter, SpeedLimiter
from moltrex.core.settings import Settings
from moltrex.platform import disks

log = logging.getLogger(__name__)

MIN_SPLIT = 1024 * 1024  # don't split stretches shorter than 2 x this
READ_CHUNK = 64 * 1024
WRITE_BUFFER = 1024 * 1024  # bytes gathered per disk write...
# ...or whatever arrived within this long. A slow connection (or a speed limit) would
# otherwise show no progress for a minute while it fills the buffer.
FLUSH_AFTER = 0.5
CHECKPOINT_EVERY = 3.0  # seconds
RECONNECTS = 3  # per segment, before the whole download fails over to the scheduler
# A busy server's Retry-After up to this long is waited out by the connection itself; a longer
# one goes to the scheduler, which announces the wait (JobRetrying).
BUSY_PATIENCE = 30.0
# Never fill a drive to its last byte: some programs (and btrfs) cope badly with that.
SPARE_BYTES = 64 * 1024 * 1024
DEFAULT_USER_AGENT = f"Moltrex/{__version__}"
CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")

# Never forwarded from the browser's request: they're per-connection, ours to set, or (cookies,
# credentials) handled by the leak-free redirect layer instead of riding along as raw headers.
_NOT_FORWARDED = frozenset(
    {
        "host", "range", "if-range", "content-length", "accept-encoding", "connection",
        "keep-alive", "transfer-encoding", "te", "upgrade", "cookie", "authorization",
        "proxy-authorization", "user-agent", "referer",
    }
)  # fmt: skip

# What a sign-in page comes as, and the names of files that are web pages themselves.
_WEB_PAGE_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_WEB_PAGE_NAMES = frozenset(
    {".html", ".htm", ".xhtml", ".shtml", ".mhtml", ".php", ".asp", ".aspx", ".jsp"}
)

_TRANSIENT = (aiohttp.ClientError, asyncio.TimeoutError, *PROXY_TRANSIENT)


class _Incomplete(Exception):
    """The body ended before the segment did: treated like a dropped connection."""


class _Restart(Exception):
    """The resumed file no longer matches the server's: start this download from zero."""


class _Busy(Exception):
    """An extra connection was refused with 429/503: the server caps connections per client.
    The download carries on with the connections it has; only the last one fails it."""

    def __init__(self, error: DownloadError) -> None:
        super().__init__(str(error))
        self.error = error


def _http_error(response: aiohttp.ClientResponse) -> DownloadError:
    """`http_error` for a response, with the server's Retry-After if it sent one."""
    wait = retry_after(response.headers.get(hdrs.RETRY_AFTER), time.time())
    return http_error(response.status, response.reason, wait)


class HttpDownloader:
    """`Downloader` (and `ManagedBackend`) for http:// and https:// links."""

    name = "http"

    def __init__(
        self,
        *,
        limiter: HostLimiter,
        resolver: AbstractResolver | None = None,
        clock: Clock | None = None,
        min_split: int = MIN_SPLIT,
        checkpoint_every: float = CHECKPOINT_EVERY,
        reconnect_delay: float = 0.5,
        system_proxy: SystemProxy = lambda _url: None,
    ) -> None:
        self.limiter = limiter
        self._resolver = resolver
        self._clock = clock or SystemClock()
        self.min_split = min_split
        self.checkpoint_every = checkpoint_every
        self.reconnect_delay = reconnect_delay
        self.settings = Settings()
        self._system_proxy = system_proxy  # the desktop's proxy, per address (D49)
        self._pools: dict[Route, _Pool] = {}  # one connection pool per route in use
        self._disk = ThreadPoolExecutor(max_workers=4, thread_name_prefix="moltrex-disk")
        # The total speed limit across every download and connection of this engine (D34).
        self.speed = SpeedLimiter(self._clock)

    # --- ManagedBackend ----------------------------------------------------------------------

    def configure(self, settings: Settings) -> None:
        self.settings = settings  # read at the start of each download
        self.speed.set_rate(settings.speed.limit_kib_per_s * 1024)  # live: running ones too

    async def aclose(self) -> None:
        for pool in self._pools.values():
            await pool.connector.close()
        self._pools.clear()
        await asyncio.to_thread(self._disk.shutdown, wait=True)

    # --- Downloader --------------------------------------------------------------------------

    def handles(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
            _ = parts.port  # raises when it isn't one ("http://a:99999999/")
        except ValueError:
            return False
        return parts.scheme in ("http", "https") and bool(parts.hostname)

    async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
        return await _Transfer(self, task, events).run()

    async def discard(self, task: DownloadTask) -> None:
        checkpoint = Checkpoint.loads(task.resume_state)
        if checkpoint is not None:
            await self.disk(lambda: (task.dest_dir / checkpoint.part).unlink(missing_ok=True))

    # --- shared plumbing ---------------------------------------------------------------------

    def route(self, target: str) -> Route:
        """Where a new download from `target` connects through, per the current settings (the
        desktop's "no proxy" list can send some addresses direct)."""
        return route_for(self.settings.proxy, self._system_proxy, target)

    @contextlib.asynccontextmanager
    async def lease(self, target: str) -> AsyncGenerator[tuple[Route, aiohttp.TCPConnector]]:
        """The connection pool for `target`'s route, shared by every download using it.

        A proxy change applies to downloads that start afterwards. Running ones finish on the
        pool they started with, which closes when its last download lets go. The route is
        picked once, from the address the download starts at: a redirect elsewhere stays on
        it, like a browser's connection that's already open."""
        route = self.route(target)
        pool = self._pools.get(route)
        if pool is None or pool.connector.closed:
            pool = self._pools[route] = _Pool(route.connector(resolver=self._resolver))
            log.info("connecting via %s", route.label)
        pool.users += 1
        try:
            yield route, pool.connector
        finally:
            pool.users -= 1
            await self._close_idle(keep=self.route(target))

    async def _close_idle(self, *, keep: Route) -> None:
        for route, pool in list(self._pools.items()):
            if route != keep and not pool.users:
                del self._pools[route]
                await pool.connector.close()

    async def disk[T](self, fn: Callable[[], T]) -> T:
        """Run blocking file I/O on the disk pool, never on the event loop.

        A started disk job is always waited for, even when the caller is cancelled (pause,
        or the end of a download): a thread can't be stopped, and until it's done it may
        hold the .part open, which Windows won't rename or delete. The cancellation carries
        on as soon as the job ends."""
        job = asyncio.get_running_loop().run_in_executor(self._disk, fn)
        try:
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            await _until_done(job)
            raise


@dataclass
class _Pool:
    connector: aiohttp.TCPConnector
    users: int = 0


class _Transfer:
    """One run of one download (a resume is a new _Transfer with the old checkpoint)."""

    session: aiohttp.ClientSession  # set at the start of run()

    def __init__(self, dl: HttpDownloader, task: DownloadTask, events: DownloadEvents) -> None:
        self.dl = dl
        self.task = task
        self.events = events
        self.settings = dl.settings
        self.resume_from = Checkpoint.loads(task.resume_state)
        self.plan: SegmentPlan | None = None
        self.meta: Checkpoint | None = None  # everything but the segments
        self.part: Path | None = None
        self.filename = sanitise(task.filename) if task.filename else None
        # Credentials (incl. URL userinfo) are bound to the ORIGINAL origin; the URL loses them.
        self.url, self.credentials = redirects.split_credentials(URL(task.url), task.request)
        self.credential_origin = redirects.origin(self.url)
        # The user's login for the site that asked (D33); one per download, it learns the scheme.
        self.login = auth.LoginMiddleware(task.login) if task.login else None
        # self.url becomes the post-redirect URL after the probe
        self.workers: asyncio.TaskGroup | None = None
        self.route = Route()  # set for the run by the engine's lease()
        # One checkpoint at a time: the ticker and the first write's checkpoint can overlap,
        # and whichever fsync finished last would report last, possibly an OLDER snapshot.
        self._checkpointing = asyncio.Lock()
        self.resumed: Segment | None = None  # the first unfinished segment of a restored plan
        self.placed = False  # the file has its final name; there's no .part left to resume
        self.live = 0  # connections currently working on this download

    # --- the run -------------------------------------------------------------------------------

    async def run(self) -> DownloadResult:
        timeout = aiohttp.ClientTimeout(
            total=None,
            sock_connect=self.settings.connections.timeout_seconds,
            sock_read=self.settings.connections.timeout_seconds,
        )
        ticker: asyncio.Task[None] | None = None
        try:
            self.resumed = await self._restore_plan()
            if self.plan is not None and self.plan.complete:
                # every byte was on disk before a crash; only the rename was missing
                return await self._finish()
            async with (
                self.dl.lease(str(self.url)) as (self.route, connector),
                aiohttp.ClientSession(
                    connector=connector,
                    connector_owner=False,
                    auto_decompress=False,
                    timeout=timeout,
                    headers=self._headers(),
                    cookie_jar=redirects.cookie_jar(self.task.cookies),
                ) as self.session,
            ):
                try:
                    async with asyncio.TaskGroup() as tg:
                        self.workers = tg
                        tg.create_task(self._worker(probe=True))
                        ticker = asyncio.create_task(self._tick())
                except ExceptionGroup as group:
                    raise _first_error(group) from None
            # Stop checkpointing BEFORE the final move: a ticker fsync holds the .part open,
            # and Windows won't let go of a name that's open (WinError 32).
            await _stop(ticker)
            return await self._finish()
        finally:
            await _stop(ticker)
            if self.plan is not None and not self.placed:
                # Pause, failure or shutdown: leave a resume point. Also when every byte is
                # already in (a pause just before the rename): resuming then only renames.
                await self._checkpoint()

    async def _worker(self, *, probe: bool = False) -> None:
        """One connection: the probe (if asked), then keep taking work until none is left.

        A connection the server refuses as "too busy" (429/503) bows out and gives its work
        back, as long as another connection is still going: servers that cap connections per
        client are common, and the download simply continues on fewer. The last connection
        waits and tries again instead (see `_fetch`); only if the server keeps refusing, or
        asks for a long wait, does the download fail over to the scheduler."""
        seg: Segment | None = None
        self.live += 1
        try:
            if probe:
                self._release(await self._fetch(None))
            while (seg := self._claim()) is not None:
                try:
                    await self._fetch(seg)
                except _Busy as busy:
                    if self.live > 1:  # decided with no await in between: never all bow out
                        log.info("server busy, continuing on fewer connections: %s", busy)
                        return
                    raise busy.error from None
                self._release(seg)
                seg = None
        finally:
            self.live -= 1
            if seg is not None:
                self._release(seg)  # cancelled or bowed out mid-segment: its rest is free again

    def _claim(self) -> Segment | None:
        return (
            self.plan.claim()
            if self.plan is not None and self.meta and self.meta.resumable
            else None
        )

    def _release(self, seg: Segment) -> None:
        if self.plan is not None:
            self.plan.release(seg)

    # --- one connection's work -----------------------------------------------------------------

    async def _fetch(self, seg: Segment | None) -> Segment:
        """Download `seg` to its end, reconnecting on transient errors. `seg=None` is the probe:
        it decides the plan, then continues as the first segment. Returns the segment worked on."""
        failures = 0
        while True:
            host = self.url.host or ""
            before = seg.pos if seg is not None else -1
            try:
                limiter = self.dl.limiter
                slot: str | None = host
                await limiter.acquire(host)
                try:
                    if seg is None:
                        seg, response = await self._probe()
                    else:
                        response = await self._open_range(seg)
                    try:
                        final = self.url.host or ""
                        if final != slot:  # redirected to another website: move our slot there
                            await limiter.release(slot)  # release FIRST (no hold-and-wait)
                            slot = None
                            await limiter.acquire(final)
                            slot = final
                        eof = await self._stream(seg, response)
                    finally:
                        response.close()
                finally:
                    if slot is not None:
                        await limiter.release(slot)
                if seg.end is None and eof:  # unknown size: the end of the body is the end
                    seg.end = seg.claimed = seg.pos
                    assert self.plan is not None  # noqa: S101
                    self.plan.size = seg.pos
                if seg.complete:
                    return seg
                raise _Incomplete(f"body ended at {seg.pos} of {seg.end}")
            except _Restart:
                raise
            except _Busy as busy:
                if self.live > 1:
                    raise  # another connection carries on; this one bows out (see _worker)
                # The last connection: a capped server may still count our previous request
                # as open for a moment. Wait like after a drop, unless it asks for longer.
                asked = busy.error.retry_after or 0.0
                if asked > BUSY_PATIENCE or failures >= RECONNECTS:
                    raise busy.error from None
                failures += 1
                log.debug("server busy on the last connection; waiting (%s)", busy)
                backoff = self.dl.reconnect_delay * 2 ** (failures - 1)
                await self.dl._clock.sleep(max(backoff, asked))  # pyright: ignore[reportPrivateUsage]
            except (*_TRANSIENT, _Incomplete) as exc:
                if seg is not None and seg.complete:
                    return seg  # e.g. a lying Content-Length: we already have every byte
                resumable = bool(self.meta and self.meta.resumable)
                if seg is not None and resumable and seg.pos > before:
                    failures = 0  # it moved forward: flaky, not dead (aiohttp drops buffered bytes)
                failures += 1
                if failures > RECONNECTS:
                    raise network_error(exc) from exc
                log.debug("reconnecting (%s): %s", type(exc).__name__, exc)
                if seg is not None and not resumable:
                    seg = None  # no Range support: the only way back is a fresh probe from zero
                    self.resumed = None
                await self.dl._clock.sleep(self.dl.reconnect_delay * 2 ** (failures - 1))  # pyright: ignore[reportPrivateUsage]

    async def _probe(self) -> tuple[Segment, aiohttp.ClientResponse]:
        """First request: learn size, resumability and the final URL; set up the .part file."""
        for _attempt in range(2):
            resumed = self.resumed
            start = resumed.pos if resumed is not None else 0
            # Resuming: If-Range makes an updated file come back whole (200) instead of
            # letting us stitch its bytes onto the old version's.
            response = await self._get(start, if_range=self._if_range() if resumed else None)
            try:
                seg = await self._adopt(response, resumed, start)
            except _Restart as why:
                response.close()
                log.info("restarting %s from zero: %s", self.task.job_id, why)
                self.resumed = None
                continue
            except BaseException:
                response.close()
                raise
            return seg, response
        raise changed_on_server("the file kept changing while Moltrex tried to resume it")

    async def _restore_plan(self) -> Segment | None:
        """From a resumable checkpoint whose .part still exists: the first unfinished segment."""
        cp = self.resume_from
        if cp is None or not cp.resumable or cp.size is None:
            return None
        part = self.task.dest_dir / cp.part
        if not await self.dl.disk(part.exists):
            return None
        try:
            plan = SegmentPlan.restore(list(cp.segments), size=cp.size, min_split=self.dl.min_split)
        except ValueError:
            return None
        self.plan, self.part, self.meta = plan, part, cp
        self.filename = self.filename or cp.part.rsplit(".", 2)[0]
        return plan.claim()

    async def _adopt(
        self, response: aiohttp.ClientResponse, resumed: Segment | None, start: int
    ) -> Segment:
        """Interpret the probe response and make the plan match it."""
        if response.status not in (200, 206):
            if response.status == 416 and resumed is not None:
                raise _Restart("the server's file is shorter than our partial download")
            raise _http_error(response)
        if self._is_web_page_instead(response):
            # A signed-out session answers with its sign-in page. Never mistake that for a new
            # version of the file: "starting over" would wipe what's here and save the page.
            raise link_expired(
                f"HTTP {response.status}: a web page ({response.content_type}) instead of the file"
            )
        self.url = response.url
        etag, modified = response.headers.get("ETag"), response.headers.get("Last-Modified")

        if response.status == 206:
            first, total = _content_range(response)
            if total is None or first != start:
                raise _Restart(f"unexpected Content-Range {response.headers.get('Content-Range')}")
            if resumed is not None:
                assert self.plan is not None and self.meta is not None  # noqa: S101
                if total != self.plan.size:
                    raise _Restart(f"size changed from {self.plan.size} to {total}")
                if changed := self._changed(etag, modified):  # for servers that ignore If-Range
                    raise _Restart(changed)
                self._announce(self.meta)
                return resumed
            return await self._start_fresh(
                total, resumable=True, etag=etag, modified=modified, named_by=response
            )

        if resumed is not None and response.headers.get("Accept-Ranges") == "bytes":
            # It supports ranges but sent the whole file: If-Range didn't match, so the file
            # changed. Start again with a fresh probe, so the new file gets every connection.
            raise _Restart("the file changed on the server")
        if resumed is not None:  # asked for a range, got the whole file: _start_fresh wipes .part
            log.info(
                "restarting %s from zero: the server stopped supporting resume", self.task.job_id
            )
        return await self._start_fresh(
            response.content_length, resumable=False, etag=etag, modified=modified,
            named_by=response,
        )  # fmt: skip

    def _is_web_page_instead(self, response: aiohttp.ClientResponse) -> bool:
        """Whether the server sent a web page where the rest of our file should be (D73). Only
        asked once part of the file is here: a first download may well be a web page. A page of
        exactly the file's size is the file, under a wrong Content-Type."""
        had = self.resume_from
        if had is None or not any(pos > start for start, _end, pos in had.segments):
            return False
        if response.content_type not in _WEB_PAGE_TYPES:
            return False
        name = self.filename or had.part.rsplit(".", 2)[0]
        if Path(name).suffix.lower() in _WEB_PAGE_NAMES:
            return False
        total = _content_range(response)[1] if response.status == 206 else response.content_length
        return total is None or total != had.size

    async def _start_fresh(
        self,
        size: int | None,
        *,
        resumable: bool,
        etag: str | None,
        modified: str | None,
        named_by: aiohttp.ClientResponse,
    ) -> Segment:
        headers = named_by.headers
        self.filename = self.filename or naming.resolve(
            None, headers.get("Content-Disposition"), self.url, headers.get("Content-Type")
        )
        part_name = (
            self.resume_from.part
            if self.resume_from is not None
            else f"{self.filename}.{self.task.job_id[:8]}.part"
        )
        self.part = self.task.dest_dir / part_name
        self.meta = Checkpoint(part_name, size, resumable, etag, modified)
        self.plan = SegmentPlan.fresh(size, min_split=self.dl.min_split)
        # Claim segment 0 for this (probe) connection NOW, before any await: once the other
        # connections are started they'd happily take it, and this response streams from byte 0.
        seg = self.plan.claim()
        assert seg is not None and seg.start == 0  # noqa: S101 - a fresh plan has one free segment
        part = self.part

        def preallocate() -> None:
            if size:
                check_room(part.parent, size)  # before a single byte is written (D32)
            try:
                with part.open("wb") as f:  # truncates whatever an older attempt left behind
                    # Really reserve the space where that's cheap, so a full drive fails now
                    # and not at 80%; elsewhere a sparse file, as before.
                    if size and not disks.reserve(f.fileno(), size):
                        f.truncate(size)
            except OSError:
                part.unlink(missing_ok=True)  # no empty .part left behind
                raise

        try:
            await self.dl.disk(preallocate)
        except OSError as exc:
            raise disk_error(exc) from exc
        self._announce(self.meta)
        await self._checkpoint()  # the .part exists now: make sure discard() can find it
        return seg

    def _announce(self, meta: Checkpoint) -> None:
        """Tell the core what we know, and start the other connections."""
        assert self.plan is not None  # noqa: S101
        size = meta.size
        wanted = self.settings.connections.per_download
        multi = meta.resumable and size is not None and size >= 2 * self.dl.min_split
        self.events.metadata(
            filename=self.filename,
            size_total=size,
            capabilities=Capabilities(
                resumable=meta.resumable,
                multi_connection=multi and wanted > 1,
                known_size=size is not None,
            ),
        )
        if multi and self.workers is not None:
            for _ in range(wanted - 1):
                self.workers.create_task(self._worker())

    async def _open_range(self, seg: Segment) -> aiohttp.ClientResponse:
        assert seg.end is not None  # noqa: S101 - only resumable segments get here
        # No If-Range here: a changed file shows up in this 206's ETag/Last-Modified anyway,
        # and If-Range would only make the server send the whole new file for us to drop.
        response = await self._get(seg.pos, seg.end - 1)
        try:
            if response.status != 206:
                if response.status == 200:
                    raise changed_on_server("the server stopped supporting resume mid-download")
                if response.status in BUSY:
                    raise _Busy(_http_error(response))
                raise _http_error(response)
            first, total = _content_range(response)
            assert self.plan is not None  # noqa: S101
            if first != seg.pos or total != self.plan.size:
                raise changed_on_server(f"Content-Range {response.headers.get('Content-Range')}")
            etag, modified = response.headers.get("ETag"), response.headers.get("Last-Modified")
            if changed := self._changed(etag, modified):
                raise changed_on_server(changed)
        except BaseException:
            response.close()
            raise
        return response

    def _if_range(self) -> str | None:
        """The validator for If-Range: the strong ETag, else Last-Modified. (RFC 9110 forbids
        weak ETags there: they promise "equivalent", not "byte-identical".)"""
        if self.meta is None:
            return None
        if self.meta.etag and not self.meta.etag.startswith("W/"):
            return self.meta.etag
        return self.meta.last_modified

    def _changed(self, etag: str | None, modified: str | None) -> str | None:
        """Why the server's file isn't the one we started (None: as far as we can tell, it is).
        ETags decide when both sides have one; Last-Modified only when they don't. With
        neither, only the size can tell (a same-size swap needs Phase 4's hash checks)."""
        assert self.meta is not None  # noqa: S101 - only called once the plan exists
        if self.meta.etag and etag:
            return None if etag == self.meta.etag else f"ETag {self.meta.etag} -> {etag}"
        if self.meta.last_modified and modified and modified != self.meta.last_modified:
            return f"Last-Modified {self.meta.last_modified} -> {modified}"
        return None

    async def _get(
        self, start: int, end: int | None = None, *, if_range: str | None = None
    ) -> aiohttp.ClientResponse:
        rng = f"bytes={start}-{'' if end is None else end}"
        headers = {"Range": rng}
        if if_range:
            headers["If-Range"] = if_range
        try:
            response = await redirects.get(
                self.session,
                self.url,
                headers=headers,
                credentials=self.credentials,
                credential_origin=self.credential_origin,
                referrer=self.task.request.referrer,
                proxy=self.route.proxy,
                login=self.login,
            )
        except aiohttp.ClientHttpProxyError as exc:  # an https tunnel the proxy refused
            raise proxy_refused(f"CONNECT {exc.status}") from exc
        except ProxyError as exc:  # SOCKS: wrong password, or the proxy won't go there
            raise proxy_refused(f"{type(exc).__name__}: {exc}") from exc
        if response.status == 401:  # the site wants a login, or refused ours (D33)
            error = auth.login_required(response, self.task.login)
            response.close()
            raise error
        return response

    async def _stream(self, seg: Segment, response: aiohttp.ClientResponse) -> bool:
        """Copy the body into the segment's region. Returns True if the body hit EOF, False if
        we stopped early because the segment ended (it was split, or it's done)."""
        assert self.part is not None  # noqa: S101
        part = self.part
        # Second lock on golden rule 3: the bytes this response carries must start exactly where
        # this segment writes. A mismatch is a bug, and failing beats a silently corrupt file.
        first = _content_range(response)[0] if response.status == 206 else 0
        if first != seg.pos:
            raise internal(f"offset {first} != {seg.pos}")
        try:
            handle: IO[bytes] = await self.dl.disk(lambda: part.open("r+b"))
        except OSError as exc:
            raise disk_error(exc) from exc
        buffer, base = bytearray(), seg.pos
        clock = self.dl._clock  # pyright: ignore[reportPrivateUsage]
        flushed_at = clock.monotonic()
        try:
            eof = True
            async for chunk in response.content.iter_chunked(READ_CHUNK):
                if seg.end is not None:
                    room = seg.end - (base + len(buffer))
                    if room <= 0:
                        eof = False
                        break
                    chunk = chunk[:room]
                buffer += chunk
                seg.claimed = base + len(buffer)
                await self.dl.speed.take(len(chunk))  # over the limit: stop reading a while
                if self.task.speed is not None:  # this download's own limit (D39)
                    await self.task.speed.take(len(chunk))
                if (
                    len(buffer) >= WRITE_BUFFER
                    or seg.claimed == seg.end
                    or clock.monotonic() - flushed_at >= FLUSH_AFTER
                ):
                    await self._write(handle, base, buffer, seg)
                    buffer, base = bytearray(), seg.pos
                    flushed_at = clock.monotonic()
            if buffer:
                await self._write(handle, base, buffer, seg)
            return eof
        except _TRANSIENT:
            # The connection broke, but what's already in our buffer arrived intact: keep it.
            # (Dropping it means a server that cuts out every 500 KB never gets past 1 MiB.)
            if buffer:
                await self._write(handle, base, buffer, seg)
            raise
        finally:
            await self.dl.disk(handle.close)

    async def _write(self, handle: IO[bytes], offset: int, buffer: bytearray, seg: Segment) -> None:
        data = bytes(buffer)

        def write() -> None:
            handle.seek(offset)
            handle.write(data)
            handle.flush()  # into the OS, so a later fsync from any handle covers it

        try:
            await self.dl.disk(write)
        except OSError as exc:
            raise disk_error(exc) from exc
        seg.pos = offset + len(data)
        assert self.plan is not None  # noqa: S101
        self.events.progress(self.plan.done, self.plan.size)

    # --- checkpoints and the finish ---------------------------------------------------------

    async def _tick(self) -> None:
        while True:
            await self.dl._clock.sleep(self.dl.checkpoint_every)  # pyright: ignore[reportPrivateUsage]
            await self._checkpoint()

    async def _checkpoint(self) -> None:
        """fsync, THEN report: the checkpoint never claims bytes a power cut could lose.

        Everything it reports is captured before the fsync's await, as one consistent picture
        (a restart from zero can swap the plan meanwhile), and checkpoints are serialised, so
        each one directly follows its own fsync and they're reported in order."""
        async with self._checkpointing:
            plan, meta, part = self.plan, self.meta, self.part
            if plan is None or meta is None or part is None:
                return
            state = Checkpoint(
                meta.part, plan.size, meta.resumable, meta.etag, meta.last_modified,
                tuple(plan.snapshot()),  # cursors first: anything written later isn't claimed
            ).dumps()  # fmt: skip
            try:
                await self.dl.disk(lambda: _fsync(part))
            except OSError:
                log.warning("couldn't fsync %s; skipping this checkpoint", part.name)
                return
            self.events.checkpoint(state)

    async def _finish(self) -> DownloadResult:
        assert self.plan is not None and self.part is not None and self.filename  # noqa: S101
        part, name, size = self.part, self.filename, self.plan.size or 0
        rules = self.task.organise

        placed: list[Path] = []

        def finalise() -> Path:
            _fsync(part)
            placed.append(naming.place(part, name, rules))  # never over an existing file
            self.placed = True
            return placed[0]

        try:
            final = await self.dl.disk(finalise)
        except OSError as exc:
            raise disk_error(exc) from exc
        except asyncio.CancelledError:
            if not placed:
                raise
            # Paused or quit while the file was being moved, and the move finished: it's done.
            # Raising would make the resume download it all again as "name (1)" (the commit
            # point, see core/downloader.py).
            keep_finished_result()
            final = placed[0]
        self.events.progress(size, size)
        return DownloadResult(path=final, size=size)

    def _headers(self) -> dict[str, str]:
        request = self.task.request
        headers = {k: v for k, v in request.headers if k.lower() not in _NOT_FORWARDED}
        headers["User-Agent"] = (
            self.settings.advanced.user_agent or request.user_agent or DEFAULT_USER_AGENT
        )
        headers["Accept-Encoding"] = "identity"
        headers.setdefault("Accept", "*/*")
        return headers  # Referer and credentials are decided per hop (redirects.py)


# --- helpers ---------------------------------------------------------------------------------


def _content_range(response: aiohttp.ClientResponse) -> tuple[int | None, int | None]:
    match = CONTENT_RANGE.match(response.headers.get("Content-Range", ""))
    if not match:
        return None, None
    first, _last, total = match.groups()
    return int(first), None if total == "*" else int(total)


def _first_error(group: BaseExceptionGroup[Any]) -> BaseException:
    """TaskGroup wraps failures in a group; the caller wants the first real one."""
    for exc in group.exceptions:
        if isinstance(exc, BaseExceptionGroup):
            return _first_error(exc)  # pyright: ignore[reportUnknownArgumentType]
        if isinstance(exc, DownloadError):
            return exc
    return group.exceptions[0]


def check_room(folder: Path, size: int) -> None:
    """Refuse a download the drive can't hold, before it starts (D32). Blocking: disk pool."""
    limit = disks.max_file_size(folder)
    if limit is not None and size > limit:
        raise DownloadError(
            JobError(
                ErrorKind.TOO_BIG_FOR_DRIVE,
                f"{size} bytes; the drive at {folder} ({disks.filesystem_type(folder)}) "
                f"holds at most {limit} bytes per file",
            ),
            retryable=False,
        )
    free = disks.free_bytes(folder)
    if size + SPARE_BYTES > free:
        raise DownloadError(
            JobError(
                ErrorKind.DISK_FULL,
                f"needs {size} bytes (+{SPARE_BYTES} spare); {free} bytes free at {folder}",
            ),
            retryable=False,
        )


async def _stop(task: asyncio.Task[None] | None) -> None:
    """Cancel `task` and wait until it has really stopped (its disk job too; see disk())."""
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _until_done(job: asyncio.Future[Any]) -> None:
    """Wait for `job` to finish, however often we're cancelled meanwhile (the caller re-raises
    its own cancellation afterwards). Its outcome is consumed: the caller is going away."""
    while not job.done():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait({job})
    if not job.cancelled():
        job.exception()  # mark it retrieved, so asyncio doesn't log "never retrieved"


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
