# SPDX-License-Identifier: GPL-3.0-or-later
"""The `JobStore` contract: how the core persists jobs without knowing it's SQLite (D3).

The core depends on this Protocol; `moltrex.store.sqlite` implements it and the composition root
plugs the two together. Calls are synchronous and quick. CoreAPI (Round B) runs them on one
dedicated worker thread, so an fsync never stalls the asyncio loop that moves the bytes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Protocol

from moltrex.core.job import BrowserCookie, Job

log = logging.getLogger(__name__)


class StoreError(Exception):
    """Base class for store problems the app should tell the user about."""


class StoreTooNewError(StoreError):
    """The queue was written by a newer Moltrex. We refuse to touch it rather than risk it."""


class StoreUnavailableError(StoreError):
    """The queue exists but can't be opened right now (locked, unreadable, an I/O hiccup).
    Unlike corruption, that's about the moment, not the file: it's left untouched."""


class JobStore(Protocol):
    """The queue. A job's browser cookies (D56) are saved with it and go with it: when a write
    marks the job done, or it's deleted, its cookies are deleted in that same transaction."""

    def add(self, job: Job, cookies: Sequence[BrowserCookie] = ()) -> None:
        """Insert a new job, with its cookies, in one transaction. Raises KeyError if the id
        already exists."""
        ...

    def update(self, job: Job) -> None:
        """Replace the stored job with this snapshot. Raises KeyError if it doesn't exist."""
        ...

    def relink(self, job: Job, cookies: Sequence[BrowserCookie]) -> None:
        """Replace the stored job AND its cookies in one transaction: a new link with the old
        link's cookies (or the other way round) must never be what a crash leaves behind.
        Raises KeyError if it doesn't exist."""
        ...

    def saved_cookies(self) -> dict[str, tuple[BrowserCookie, ...]]:
        """Every job's saved cookies, by job id (jobs without any are left out)."""
        ...

    def update_many(self, jobs: Sequence[Job]) -> None:
        """Replace several jobs in ONE transaction (one fsync), e.g. after a reorder."""
        ...

    def get(self, job_id: str) -> Job | None: ...

    def list_jobs(self) -> list[Job]:
        """All jobs in queue order (position, then creation time)."""
        ...

    def delete(self, job_id: str) -> bool:
        """Remove a job. Returns False if it wasn't there."""
        ...

    def delete_many(self, job_ids: Sequence[str]) -> int:
        """Remove several jobs in ONE transaction (one fsync), e.g. "Clear history". Ids that
        aren't there are skipped. Returns how many went."""
        ...

    def next_position(self) -> int:
        """The position that puts a new job at the end of the queue."""
        ...

    def close(self) -> None: ...


class StoreWorker:
    """Runs every `JobStore` call on one dedicated thread, strictly in submission order.

    Why one thread: with `synchronous=FULL` (D20) each commit waits for the disk, which can take
    milliseconds or (on a sleepy USB drive) much longer. That must never freeze the asyncio loop
    that moves everyone's bytes. One thread also means FIFO: if a checkpoint write is submitted
    before a "paused" write, it lands before it, so the disk always ends on the newest snapshot.

    Once submitted, a write always happens, even if the coroutine that awaited it is cancelled.
    """

    def __init__(self, store: JobStore) -> None:
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moltrex-db")

    def call[**P, T](self, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> Awaitable[T]:
        """Queue `fn` on the store thread NOW and return an awaitable for its result.

        Deliberately not `async def`: the write joins the FIFO at the moment of the call, not
        whenever the caller's coroutine first runs. That keeps "submitted in this order" true
        even for writes whose result someone awaits later.
        """
        future = self._pool.submit(fn, *args, **kwargs)
        # shield: cancelling the awaiting caller must not cancel a write that's already queued
        return asyncio.shield(asyncio.wrap_future(future))

    def submit[**P](self, fn: Callable[P, object], *args: P.args, **kwargs: P.kwargs) -> None:
        """Fire-and-forget (checkpoints). Failures are logged, never raised into the caller."""
        self._pool.submit(fn, *args, **kwargs).add_done_callback(_log_failure)

    def close(self) -> None:
        """Finish every queued write, then close the store."""
        self._pool.shutdown(wait=True)
        self.store.close()


def _log_failure(future: Future[object]) -> None:
    if not future.cancelled() and (exc := future.exception()) is not None:
        log.error("background queue write failed", exc_info=exc)
