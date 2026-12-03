# SPDX-License-Identifier: GPL-3.0-or-later
"""The `Downloader` contract (D5): the only thing the core knows about any backend.

HTTP, yt-dlp, gallery-dl and libtorrent all plug in here. The queue, the store, the UI and the
plugins never learn which one is running a job (golden rule 1).

**The one idea that keeps this small: pause = cancel, resume = run again.**

A backend doesn't implement pause. The core runs `download()` as an asyncio task. To pause (or
when the app shuts down) it *cancels* that task. The backend saves where it got to through
`events.checkpoint(...)`, writing as it goes and flushing in a `finally:` on the way out. To
resume, the core calls `download()` again with that checkpoint in `task.resume_state`. One code
path covers pause, quitting the app and crash recovery, which is why crash safety (Round D) can
be tested by literally killing the process.

Lifecycle of one call:

    download(task, events)
      ├─ events.metadata(...)     once the backend knows the name/size/capabilities
      ├─ events.progress(...)     as bytes arrive (the core throttles what it forwards)
      ├─ events.checkpoint(...)   every few seconds, and on cancellation
      └─ returns DownloadResult   when the file is complete on disk
         raises DownloadError     when it can't finish (with a plain-language JobError)
         raises CancelledError    when paused/stopped (after checkpointing)

    discard(task)                 after a cancel-for-good: delete partial files

**The commit point.** Once the finished file has its final name, the download is done, even
if a cancel arrives in the same instant (the user pressed Pause, or the app is quitting while
the file is being moved). The backend then *returns the result* instead of raising
CancelledError, after calling `keep_finished_result()`. Raising would leave the core with a
paused job whose partial file no longer exists, and resuming it would download the whole file
again as `name (1).ext`. The core treats such a result as DONE, whatever the cancel was for.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, JobError, RequestInfo, SiteLogin
from moltrex.core.limits import SpeedLimiter
from moltrex.core.organise import OrganiseRules
from moltrex.core.settings import Settings


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What a backend can do for one particular download (it may differ per server)."""

    resumable: bool  # can continue from a checkpoint instead of starting over
    multi_connection: bool  # is using (or could use) several connections
    known_size: bool  # the total size is known up front


@dataclass(frozen=True, slots=True)
class DownloadTask:
    """Everything a backend needs to run one job. Built by the core from a Job snapshot."""

    job_id: str
    url: str
    dest_dir: Path  # folder to download into (it exists)
    filename: str | None  # the user's or the browser's choice; None = the backend decides
    request: RequestInfo
    resume_state: bytes | None  # the last checkpoint, or None for a fresh start
    # Set when the finished file goes into a per-type subfolder of dest_dir (D30). The .part
    # stays in dest_dir until then: only the finished file's name says what type it is.
    organise: OrganiseRules | None = None
    # The browser's cookies for this download: never in the Job (the store keeps them apart, D56).
    cookies: tuple[BrowserCookie, ...] = field(default=(), repr=False)
    # The user's login for the site that asked for one (D33): memory only, like the cookies.
    login: SiteLogin | None = field(default=None, repr=False)
    # This download's own speed limit (D39), shared with the core so a change applies live.
    # A backend pays into it after each read, like the total limit; rate 0 = unlimited.
    speed: SpeedLimiter | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class DownloadResult:
    """A finished download: the complete file, in place under its final name."""

    path: Path
    size: int


def keep_finished_result() -> None:
    """Swallow the cancellation(s) of the current task: call this when a cancel arrived after the
    commit point and you're returning the result instead (see the module doc). Every pending
    cancel is undone (a job can be paused and then shut down), so asyncio's own bookkeeping
    (`Task.cancelling()`, timeouts, task groups) agrees that the task finished normally."""
    task = asyncio.current_task()
    if task is not None:
        while task.cancelling():
            task.uncancel()


class DownloadError(Exception):
    """A download couldn't finish. `retryable` tells the scheduler whether trying again can help."""

    def __init__(
        self, error: JobError, *, retryable: bool, retry_after: float | None = None
    ) -> None:
        super().__init__(error.message)
        self.error = error
        self.retryable = retryable
        # Seconds the server asked us to wait before trying again (HTTP Retry-After), if it
        # said. The scheduler waits at least this long, within a cap.
        self.retry_after = retry_after


class LoginRequiredError(DownloadError):
    """The site wants a username and password (HTTP 401). The core asks the user (D33).

    `site` is the origin that asked, `realm` the server's own label for the protected area
    (untrusted text: show it quoted, if at all), and `rejected` says the login we sent was
    refused, so the prompt can say "wrong username or password"."""

    def __init__(self, site: str, realm: str | None, *, rejected: bool, detail: str) -> None:
        super().__init__(JobError(ErrorKind.NEEDS_PASSWORD, detail), retryable=False)
        self.site = site
        self.realm = realm
        self.rejected = rejected


class DownloadEvents(Protocol):
    """How a running backend reports back to the core. Calls are cheap and never block."""

    def metadata(
        self, *, filename: str | None, size_total: int | None, capabilities: Capabilities
    ) -> None:
        """What the backend learned from the server. May be called again if it changes."""
        ...

    def progress(self, size_done: int, size_total: int | None = None) -> None:
        """Bytes safely written so far."""
        ...

    def checkpoint(self, state: bytes) -> None:
        """Opaque resume data. The core stores it and hands it back as `resume_state` later."""
        ...


class Downloader(Protocol):
    """A download backend. One instance serves many jobs at once."""

    @property
    def name(self) -> str:
        """Stable identifier saved with each job ("http", "ytdlp", ...)."""
        ...

    def handles(self, url: str) -> bool:
        """Whether this backend wants this URL (the core asks backends in priority order)."""
        ...

    async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
        """Run until the file is complete. See the module docstring for the full contract."""
        ...

    async def discard(self, task: DownloadTask) -> None:
        """Delete any partial data for `task` (after it was cancelled for good)."""
        ...


@runtime_checkable
class ManagedBackend(Protocol):
    """Optional extras for a backend that has settings or resources (sessions, thread pools).

    The scheduler calls `configure()` once at startup and again after every settings change,
    always on the core loop, and `aclose()` once at shutdown, after every download has stopped.
    A backend without either simply doesn't implement this (the fake one, for instance).
    """

    def configure(self, settings: Settings) -> None: ...

    async def aclose(self) -> None: ...
