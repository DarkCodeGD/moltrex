# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers for the kill -9 tests: run `crash_child`, peek at its queue from outside, kill it.

The queue is read straight from the SQLite file (with `query_only`) while the child is running
(WAL allows that). That's the only honest view of what would survive a crash: whatever is in the
file, nothing that's still in the child's memory.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from moltrex.backends.http.checkpoint import Checkpoint
from moltrex.platform import paths
from moltrex.store.sqlite import QUEUE_FILE_NAME

ROOT = Path(__file__).resolve().parents[2]
CHILD_TIMEOUT = 120.0  # seconds for a child to finish its download
CHECKPOINT_TIMEOUT = 60.0  # seconds to wait for a big-enough checkpoint
POLL = 0.02


@dataclass
class Row:
    state: str
    filename: str | None
    target_dir: str | None
    checkpoint: Checkpoint | None
    organise: bool = False

    @property
    def claimed(self) -> int:
        """Bytes the checkpoint says are safely in the .part file."""
        cp = self.checkpoint
        return sum(pos - start for start, _end, pos in cp.segments) if cp else 0

    def part_path(self) -> Path:
        assert self.checkpoint is not None and self.target_dir is not None
        return Path(self.target_dir) / self.checkpoint.part


def queue() -> list[Row]:
    """The jobs as the queue FILE has them. `query_only` can't write anything, but unlike a
    `mode=ro` connection it can replay the WAL of a writer that was killed (exactly what the
    app's next start does); read-only opens fail there, at least on Windows. Right after a
    kill, Windows may still hold the dead process's locks for a moment ("disk I/O error"),
    so that's retried briefly, the same way the app's store does."""
    db = paths.data_dir() / QUEUE_FILE_NAME
    for attempt in range(20):
        if not db.exists():
            return []
        try:
            return _read(db)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):  # the child hasn't created it yet
                return []
            if attempt == 19:
                raise
            time.sleep(0.1)
    return []


def _read(db: Path) -> list[Row]:
    conn = sqlite3.connect(db, timeout=5)
    try:
        conn.execute("PRAGMA query_only = ON")
        rows = conn.execute(
            "SELECT state, filename, target_dir, backend_state, organise FROM jobs"
            " ORDER BY position"
        ).fetchall()
    finally:
        conn.close()
    return [Row(s, f, t, Checkpoint.loads(b) if b else None, bool(o)) for s, f, t, b, o in rows]


class Child:
    """One run of `crash_child`, its output going to a log file (never a pipe it could fill)."""

    def __init__(self, log: Path) -> None:
        self.log = log
        self.proc: asyncio.subprocess.Process | None = None

    async def start(self, *args: str) -> None:
        with self.log.open("wb") as out:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "tests.integration.crash_child", *args,
                cwd=ROOT, stdout=out, stderr=asyncio.subprocess.STDOUT,
            )  # fmt: skip

    def output(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    async def kill(self) -> int:
        """kill -9 (TerminateProcess on Windows): no cleanup, no final checkpoint."""
        assert self.proc is not None
        self.proc.kill()
        return await self.proc.wait()

    async def finish(self) -> int:
        assert self.proc is not None
        try:
            return await asyncio.wait_for(self.proc.wait(), CHILD_TIMEOUT)
        except TimeoutError:
            self.proc.kill()
            await self.proc.wait()
            raise AssertionError(f"the child hung:\n{self.output()[-3000:]}") from None


async def wait_for_checkpoint(child: Child, at_least: int) -> Row:
    """Poll the queue file until a checkpoint claims `at_least` bytes."""
    for _ in range(int(CHECKPOINT_TIMEOUT / POLL)):
        rows = queue()
        if rows and rows[0].claimed >= at_least:
            return rows[0]
        assert child.proc is not None
        if child.proc.returncode is not None:
            raise AssertionError(f"the child exited early:\n{child.output()[-3000:]}")
        await asyncio.sleep(POLL)
    raise AssertionError(
        f"no checkpoint of {at_least} bytes in {CHECKPOINT_TIMEOUT} s:\n{child.output()[-3000:]}"
    )


async def wait_until_queued(child: Child) -> None:
    """Poll the queue file until the job is in it (before any checkpoint)."""
    for _ in range(int(CHECKPOINT_TIMEOUT / POLL)):
        if queue():
            return
        assert child.proc is not None
        if child.proc.returncode is not None:
            raise AssertionError(f"the child exited early:\n{child.output()[-3000:]}")
        await asyncio.sleep(POLL)
    raise AssertionError(f"the job never reached the queue file:\n{child.output()[-3000:]}")
