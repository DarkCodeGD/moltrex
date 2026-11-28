# SPDX-License-Identifier: GPL-3.0-or-later
"""Test doubles shared across the suite."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from moltrex.core.downloader import (
    Capabilities,
    DownloadError,
    DownloadEvents,
    DownloadResult,
    DownloadTask,
)
from moltrex.core.job import JobError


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

    def __init__(self, payload: bytes, *, chunk: int = 1024, fail_at: int | None = None) -> None:
        self.payload = payload
        self.chunk = chunk
        self.fail_at = fail_at
        self.bytes_served = 0  # across all runs: proves resume doesn't re-download
        self.runs = 0

    def handles(self, url: str) -> bool:
        return url.startswith("fake://")

    @staticmethod
    def part_path(task: DownloadTask) -> Path:
        return task.dest_dir / f"{task.filename or 'fake.bin'}.part"

    async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
        self.runs += 1
        offset = json.loads(task.resume_state)["offset"] if task.resume_state else 0
        events.metadata(
            filename=task.filename or "fake.bin",
            size_total=len(self.payload),
            capabilities=Capabilities(resumable=True, multi_connection=False, known_size=True),
        )
        part = self.part_path(task)
        with part.open("r+b" if offset else "wb") as f:
            f.truncate(offset)  # drop anything past the checkpoint (it wasn't confirmed)
            f.seek(offset)
            try:
                while offset < len(self.payload):
                    if self.fail_at is not None and offset >= self.fail_at:
                        self.fail_at = None  # fail once, like a flaky network
                        raise DownloadError(
                            JobError("network", "The connection dropped.", "fake reset"),
                            retryable=True,
                        )
                    piece = self.payload[offset : offset + self.chunk]
                    f.write(piece)
                    f.flush()
                    offset += len(piece)
                    self.bytes_served += len(piece)
                    events.progress(offset, len(self.payload))
                    await asyncio.sleep(0)  # a cancellation point, like real network I/O
            finally:
                # Always leave a checkpoint that matches what's on disk, including on cancel.
                events.checkpoint(json.dumps({"offset": offset}).encode())
        final = task.dest_dir / (task.filename or "fake.bin")
        part.replace(final)
        return DownloadResult(path=final, size=offset)

    async def discard(self, task: DownloadTask) -> None:
        self.part_path(task).unlink(missing_ok=True)
