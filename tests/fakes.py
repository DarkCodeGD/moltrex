# SPDX-License-Identifier: GPL-3.0-or-later
"""Test doubles shared across the suite."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import urlsplit

from moltrex.core.downloader import (
    Capabilities,
    DownloadError,
    DownloadEvents,
    DownloadResult,
    DownloadTask,
    LoginRequiredError,
    keep_finished_result,
)
from moltrex.core.events import CoreEvent
from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, Job, JobError, JobState, SiteLogin


class FakeClock:
    """A `moltrex.core.clock.Clock` where sleeping advances time instantly.

    `await clock.sleep(3)` moves `monotonic()` forward by 3 and yields to the event loop once,
    so code like "checkpoint every 3 s" can be tested in microseconds, deterministically.
    """

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)

    def advance(self, seconds: float) -> None:
        """Move time forward without sleeping (simulates time passing elsewhere)."""
        self.now += seconds


class Gate(Protocol):
    async def wait(self) -> object: ...


class ThreadGate:
    """A gate a test on ANOTHER thread can open, awaited without blocking the core loop.

    (A plain threading.Event.wait() inside a backend would freeze the core's whole event loop,
    the exact mistake golden rule 2 forbids.)
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open = False
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    def set(self) -> None:
        with self._lock:
            self._open = True
            waiters, self._waiters = self._waiters, []
        for loop, event in waiters:
            loop.call_soon_threadsafe(event.set)

    async def wait(self) -> bool:
        event = asyncio.Event()
        with self._lock:  # check-and-register atomically, so a set() can't slip in between
            if self._open:
                return True
            self._waiters.append((asyncio.get_running_loop(), event))
        await event.wait()
        return True


# --- Downloader doubles ---------------------------------------------------------------------------


@dataclass
class RecordingEvents:
    """A `DownloadEvents` sink that records everything, and can wake a test at a byte count."""

    metadata_calls: list[tuple[str | None, int | None, Capabilities]] = field(default_factory=list)
    progress_calls: list[tuple[int, int | None]] = field(default_factory=list)
    checkpoints: list[bytes] = field(default_factory=list)
    _waiters: list[tuple[int, asyncio.Event]] = field(default_factory=list)

    def metadata(
        self, *, filename: str | None, size_total: int | None, capabilities: Capabilities
    ) -> None:
        self.metadata_calls.append((filename, size_total, capabilities))

    def progress(self, size_done: int, size_total: int | None = None) -> None:
        self.progress_calls.append((size_done, size_total))
        for threshold, event in self._waiters:
            if size_done >= threshold:
                event.set()

    def checkpoint(self, state: bytes) -> None:
        self.checkpoints.append(state)

    async def reached(self, size_done: int) -> None:
        """Wait until progress reports at least `size_done` bytes."""
        if self.progress_calls and self.progress_calls[-1][0] >= size_done:
            return
        event = asyncio.Event()
        self._waiters.append((size_done, event))
        await event.wait()

    @property
    def last_done(self) -> int:
        return self.progress_calls[-1][0] if self.progress_calls else 0


class FakeDownloader:
    """A scripted backend that writes `payload` to disk in chunks, honouring the full D5 contract.

    Checkpoint = {"offset": bytes safely written}. It yields to the event loop between chunks so
    tests can cancel mid-download. `fail_at` raises a retryable DownloadError once that many bytes
    are in.
    """

    name = "fake"

    def __init__(
        self,
        payload: bytes,
        *,
        chunk: int = 1024,
        fail_at: int | None = None,
        fail_times: int = 1,
        retryable: bool = True,
        gate: Gate | None = None,
        on_chunk: Callable[[], None] | None = None,
        needs_login: SiteLogin | None = None,
        checkpoint_every: int = 0,
        move_gate: Gate | None = None,
        retry_after: float | None = None,
        fail_kind: ErrorKind = ErrorKind.NETWORK,
    ) -> None:
        self.payload = payload
        self.fail_kind = fail_kind  # what fail_at's error is: a reset, a full disk...
        self.chunk = chunk
        self.fail_at = fail_at
        self.fail_times = fail_times  # how many runs fail at fail_at before it starts working
        self.retryable = retryable
        self.retry_after = retry_after  # what the fake server says, like HTTP's Retry-After
        self.gate = gate  # when given, each chunk waits for it: tests hold a job "running"
        self.on_chunk = on_chunk  # e.g. advance a FakeClock per chunk
        self.needs_login = needs_login  # answers 401 until the task carries this login
        self.checkpoint_every = (
            checkpoint_every  # chunks between periodic checkpoints (0 = exit only)
        )
        # When given, the final move waits for it (set `moving` first), so a test can cancel
        # at the commit point; the move then still completes and the result is returned.
        self.move_gate = move_gate
        self.moving = asyncio.Event()
        self.started = asyncio.Event()  # set once any run has written its first chunk
        self.bytes_served = 0  # across all runs: proves resume doesn't re-download
        self.runs = 0
        self.tasks: list[DownloadTask] = []  # every task it was given, in order
        self.discarded: list[str] = []  # job ids whose partial data discard() deleted

    def handles(self, url: str) -> bool:
        return url.startswith("fake://")

    @staticmethod
    def part_path(task: DownloadTask) -> Path:
        return task.dest_dir / f"{FakeDownloader.name_for(task)}.part"

    @staticmethod
    def name_for(task: DownloadTask) -> str:
        """Like a server would: the job's own name, else the link's last path segment. Two
        fakes running side by side then don't share a `.part` file (the real engine claims
        unique names; this fake doesn't try)."""
        return task.filename or PurePosixPath(urlsplit(task.url).path).name or "fake.bin"

    async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
        self.runs += 1
        self.tasks.append(task)
        if self.needs_login is not None and task.login != self.needs_login:
            raise LoginRequiredError(
                self.needs_login.site,
                "Members",
                rejected=task.login is not None,
                detail="HTTP 401 Unauthorized",
            )
        offset = json.loads(task.resume_state)["offset"] if task.resume_state else 0
        events.metadata(
            filename=self.name_for(task),
            size_total=len(self.payload),
            capabilities=Capabilities(resumable=True, multi_connection=False, known_size=True),
        )
        part = self.part_path(task)
        with part.open("r+b" if offset else "wb") as f:
            f.truncate(offset)  # drop anything past the checkpoint (it wasn't confirmed)
            f.seek(offset)
            try:
                while offset < len(self.payload):
                    if self.fail_at is not None and offset >= self.fail_at and self.fail_times:
                        self.fail_times -= 1  # fail N times, like a flaky network
                        raise DownloadError(
                            JobError(self.fail_kind, "fake reset"),
                            retryable=self.retryable,
                            retry_after=self.retry_after,
                        )
                    if self.gate is not None and offset:
                        await self.gate.wait()
                    piece = self.payload[offset : offset + self.chunk]
                    f.write(piece)
                    f.flush()
                    offset += len(piece)
                    self.bytes_served += len(piece)
                    events.progress(offset, len(self.payload))
                    if (
                        self.checkpoint_every
                        and (offset // self.chunk) % self.checkpoint_every == 0
                    ):
                        events.checkpoint(json.dumps({"offset": offset}).encode())
                    self.started.set()
                    if self.on_chunk is not None:
                        self.on_chunk()
                    await asyncio.sleep(0)  # a cancellation point, like real network I/O
            finally:
                # Always leave a checkpoint that matches what's on disk, including on cancel.
                events.checkpoint(json.dumps({"offset": offset}).encode())
        name = self.name_for(task)
        folder = task.dest_dir
        if task.organise is not None:  # sort it, like a real backend (D30)
            folder = folder / task.organise.folder_for(name)
            folder.mkdir(exist_ok=True)
        final = folder / name
        cancelled = False
        if self.move_gate is not None:
            self.moving.set()
            try:
                await self.move_gate.wait()  # "the move is in progress"
            except asyncio.CancelledError:
                cancelled = True
        part.replace(final)
        if cancelled:
            keep_finished_result()  # the commit point (D5): done is done
        return DownloadResult(path=final, size=offset)

    async def discard(self, task: DownloadTask) -> None:
        self.discarded.append(task.job_id)
        self.part_path(task).unlink(missing_ok=True)


# --- Store + event doubles ------------------------------------------------------------------------


class MemoryJobStore:
    """A `JobStore` in a dict: fast, and it can be told to fail (`fail_next`)."""

    def __init__(self, jobs: Sequence[Job] = ()) -> None:
        self.rows: dict[str, Job] = {j.id: j for j in jobs}
        self.cookies: dict[str, tuple[BrowserCookie, ...]] = {}  # as SQLite's table (D56)
        self.history: list[Job] = []  # every snapshot ever written, in write order
        self.writes = 0
        self.closed = False

    def add(self, job: Job, cookies: Sequence[BrowserCookie] = ()) -> None:
        if job.id in self.rows:
            raise KeyError(job.id)
        self.rows[job.id] = job
        if cookies:
            self.cookies[job.id] = tuple(cookies)
        self.history.append(job)
        self.writes += 1

    def update(self, job: Job) -> None:
        if job.id not in self.rows:
            raise KeyError(job.id)
        self.rows[job.id] = job
        self._done(job)
        self.history.append(job)
        self.writes += 1

    def relink(self, job: Job, cookies: Sequence[BrowserCookie]) -> None:
        self.update(job)
        self.cookies.pop(job.id, None)
        if cookies:
            self.cookies[job.id] = tuple(cookies)

    def _done(self, job: Job) -> None:
        if job.state is JobState.DONE:  # SQLite's trigger
            self.cookies.pop(job.id, None)

    def saved_cookies(self) -> dict[str, tuple[BrowserCookie, ...]]:
        return dict(self.cookies)

    def update_many(self, jobs: Sequence[Job]) -> None:
        if missing := [j.id for j in jobs if j.id not in self.rows]:
            raise KeyError(missing)
        for job in jobs:
            self.rows[job.id] = job
            self._done(job)
        self.history.extend(jobs)
        self.writes += 1

    def get(self, job_id: str) -> Job | None:
        return self.rows.get(job_id)

    def list_jobs(self) -> list[Job]:
        return sorted(self.rows.values(), key=lambda j: (j.position, j.created_at))

    def delete(self, job_id: str) -> bool:
        self.writes += 1
        self.cookies.pop(job_id, None)  # SQLite's cascade
        return self.rows.pop(job_id, None) is not None

    def delete_many(self, job_ids: Sequence[str]) -> int:
        self.writes += 1
        for job_id in job_ids:
            self.cookies.pop(job_id, None)
        return sum(self.rows.pop(job_id, None) is not None for job_id in job_ids)

    def next_position(self) -> int:
        return max((j.position for j in self.rows.values()), default=-1) + 1

    def close(self) -> None:
        self.closed = True


class EventLog:
    """Subscribes to an EventBus, records everything, and lets a test await a condition."""

    def __init__(self, *, guard: float = 5.0) -> None:
        self.events: list[CoreEvent] = []
        self.guard = guard  # seconds before wait_for() calls it a hang
        self._changed = asyncio.Event()

    def __call__(self, event: CoreEvent) -> None:
        self.events.append(event)
        self._changed.set()

    def of[E](self, kind: type[E]) -> list[E]:
        return [e for e in self.events if isinstance(e, kind)]

    async def wait_for(self, predicate: Callable[[], bool]) -> None:
        """Wait until `predicate()` is true. A real-time guard turns a hang into a failure."""
        async with asyncio.timeout(self.guard):
            while not predicate():
                self._changed.clear()
                await self._changed.wait()
