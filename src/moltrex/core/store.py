# SPDX-License-Identifier: GPL-3.0-or-later
"""The `JobStore` contract: how the core persists jobs without knowing it's SQLite (D3).

The core depends on this Protocol; `moltrex.store.sqlite` implements it and the composition root
plugs the two together. Calls are synchronous and quick. CoreAPI (Round B) runs them on one
dedicated worker thread, so an fsync never stalls the asyncio loop that moves the bytes.
"""

from __future__ import annotations

from typing import Protocol

from moltrex.core.job import Job


class StoreError(Exception):
    """Base class for store problems the app should tell the user about."""


class StoreTooNewError(StoreError):
    """The queue was written by a newer Moltrex. We refuse to touch it rather than risk it."""


class JobStore(Protocol):
    def add(self, job: Job) -> None:
        """Insert a new job. Raises KeyError if the id already exists."""
        ...

    def update(self, job: Job) -> None:
        """Replace the stored job with this snapshot. Raises KeyError if it doesn't exist."""
        ...

    def get(self, job_id: str) -> Job | None: ...

    def list_jobs(self) -> list[Job]:
        """All jobs in queue order (position, then creation time)."""
        ...

    def delete(self, job_id: str) -> bool:
        """Remove a job. Returns False if it wasn't there."""
        ...

    def next_position(self) -> int:
        """The position that puts a new job at the end of the queue."""
        ...

    def close(self) -> None: ...
