# SPDX-License-Identifier: GPL-3.0-or-later
"""What the core announces, and the bus that delivers it.

Events carry immutable `Job` snapshots, so a subscriber on another thread can keep them as long
as it likes. Two promises:

* **Persisted before announced** (golden rule 3): JobAdded / JobChanged / JobRemoved /
  QueueReordered fire only after the store has the change. If the app dies right after the UI
  shows "Paused", the queue on disk says paused too.
* **Progress is throttled** (golden rule 2): JobProgress arrives at most about 5 times a second
  per job, plus a final one. It is not persisted: checkpoints carry the durable progress.

Callbacks run on the core thread and must be quick. The Qt bridge (Phase 2) re-emits them as
queued signals, and an async consumer pushes them into its own queue. A callback that raises is
logged and skipped, and never breaks delivery to the others.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from moltrex.core.job import Job, JobError
from moltrex.core.settings import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class JobAdded:
    job: Job


@dataclass(frozen=True, slots=True)
class JobChanged:
    """State, name, size, error or position changed (not plain progress)."""

    job: Job


@dataclass(frozen=True, slots=True)
class JobRetrying:
    """A running job failed in a way worth retrying and will try again in `wait` seconds (the
    server's Retry-After, or the usual backoff). The job stays RUNNING meanwhile; like
    JobProgress this is a live update, not persisted."""

    job_id: str
    error: JobError
    wait: float
    attempt: int  # 1 for the first retry


@dataclass(frozen=True, slots=True)
class JobProgress:
    job_id: str
    size_done: int
    size_total: int | None
    speed_bps: float  # smoothed bytes per second


@dataclass(frozen=True, slots=True)
class JobRemoved:
    job_id: str


@dataclass(frozen=True, slots=True)
class QueueReordered:
    order: tuple[str, ...]  # job ids, first runs first


@dataclass(frozen=True, slots=True)
class SettingsChanged:
    settings: Settings


@dataclass(frozen=True, slots=True)
class LoginNeeded:
    """A download stopped because its site wants a username and password (D33). The UI asks,
    then calls `CoreAPI.log_in`. Sent right after the JobChanged that marks the job FAILED."""

    job_id: str
    site: str  # the origin that asked: "https://files.example.com"
    realm: str | None  # the server's label for the protected area: untrusted text
    rejected: bool  # True: the login we sent was refused, so say "wrong username or password"


CoreEvent = (
    JobAdded
    | JobChanged
    | JobProgress
    | JobRetrying
    | JobRemoved
    | QueueReordered
    | SettingsChanged
    | LoginNeeded
)
Subscriber = Callable[[CoreEvent], None]


class EventBus:
    """Synchronous fan-out. `subscribe()` works from any thread; `emit()` runs on the core one."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self._lock = threading.Lock()

    def subscribe(self, callback: Subscriber) -> Callable[[], None]:
        """Register `callback`. Returns a function that unsubscribes it."""
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    def emit(self, event: CoreEvent) -> None:
        with self._lock:
            subscribers = list(self._subscribers)  # copy: callbacks may (un)subscribe
        for callback in subscribers:
            try:
                callback(event)
            except Exception:
                log.exception("event subscriber %r failed on %s", callback, type(event).__name__)
