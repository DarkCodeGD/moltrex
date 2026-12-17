# SPDX-License-Identifier: GPL-3.0-or-later
"""The `Job`: one download in the queue, and the state machine that governs it.

A Job is an immutable snapshot. Every change (a state transition, new progress) returns a
*new* Job instead of mutating the old one. That's what makes D2's threading model simple: the
core thread can hand a snapshot to the Qt thread (or the IPC server, or a plugin), and nobody
can see a half-updated job or change it behind the core's back.

States and the moves between them:

    ┌──────────► PAUSED ◄──────────┐
    │              │ resume        │ pause
    │              ▼               │
    QUEUED ──────────────────► RUNNING ──► VERIFYING ──► DONE
    ▲  ▲     scheduler starts      │  │          │           │
    │  └──── requeue / restart ────┘  │          │           │
    │                                 ▼          ▼           │
    └─────────── retry ──────────── FAILED ◄─────┘           │
    └───────────────────────── download again ───────────────┘

* **PAUSED → QUEUED** on resume: the job goes back in line, and the scheduler decides when it
  actually runs (it might be waiting for a free slot).
* **RUNNING → QUEUED** covers the app shutting down mid-download and crash recovery: the job
  restarts from its checkpoint next time.
* **RUNNING → DONE** directly when there's no checksum to verify.
* **Cancel is not a state.** Cancelling stops the download, deletes the partial file and removes
  the job from the queue, so there is nothing left to put in a state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Self

from moltrex.core.failures import EXPLAIN, ErrorKind, Fix


class JobState(StrEnum):
    """Where a job is in its life. The string values are what the store saves."""

    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    VERIFYING = "verifying"
    FAILED = "failed"
    DONE = "done"


#: Every legal move. Anything else is a bug and raises IllegalTransitionError.
TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.PAUSED}),
    JobState.RUNNING: frozenset(
        {JobState.PAUSED, JobState.QUEUED, JobState.VERIFYING, JobState.DONE, JobState.FAILED}
    ),
    JobState.PAUSED: frozenset({JobState.QUEUED}),
    JobState.VERIFYING: frozenset({JobState.DONE, JobState.FAILED}),
    JobState.FAILED: frozenset({JobState.QUEUED}),
    JobState.DONE: frozenset({JobState.QUEUED}),
}

#: States where a download is actively using the network or disk.
ACTIVE_STATES = frozenset({JobState.RUNNING, JobState.VERIFYING})


class IllegalTransitionError(ValueError):
    """A job was asked to move between two states that aren't connected."""


@dataclass(frozen=True, slots=True)
class JobError:
    """Why a job failed: its `ErrorKind`, and the raw facts behind it.

    The user-facing words come from one table (`failures.EXPLAIN`, D12), never from the backend:
    `message` says what happened, `action` what to do, `fix` which button the UI offers.
    `detail` is for "Details" and bug reports ("HTTP 403 Forbidden", "ECONNRESET"). Never put
    cookies, passwords or auth headers in it (golden rule 4).
    """

    kind: ErrorKind
    detail: str = ""

    @property
    def message(self) -> str:
        return EXPLAIN[self.kind].message

    @property
    def action(self) -> str:
        return EXPLAIN[self.kind].action

    @property
    def fix(self) -> Fix:
        return EXPLAIN[self.kind].fix


@dataclass(frozen=True, slots=True)
class RequestInfo:
    """How the browser asked for the file, so the download looks like the browser's request.

    Cookies never go here (D56): this is copied, shown and saved with the job, so they live in
    their own table instead (`BrowserCookie`).
    """

    referrer: str | None = None
    user_agent: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    # The web page it was started from, to go back to when the link expires (D73). Unlike the
    # referrer it's never sent anywhere, and the referrer is often cut down to the site.
    page: str | None = None
    private: bool = False  # from a private window: its page is never opened in a normal one


@dataclass(frozen=True, slots=True)
class BrowserCookie:
    """One cookie the browser had for a download, in the shape `chrome.cookies` gives it.

    Saved with its job in the queue's own cookie table until the job finishes or is removed
    (D56), never logged (golden rule 4). The HTTP engine seeds it into a per-download,
    domain-scoped jar, so it only ever reaches the hosts the browser itself would send it to.
    `repr` hides the value.
    """

    name: str
    value: str = field(repr=False)
    domain: str  # "github.com", or ".github.com" for a domain cookie
    path: str = "/"
    secure: bool = False
    host_only: bool = True  # True: only this exact host; False: the domain and its subdomains
    expires: float | None = None  # Unix seconds; None for a session cookie

    def expired(self, now: float) -> bool:
        return self.expires is not None and self.expires <= now

    def __repr__(self) -> str:
        scope = self.domain if self.host_only else f"*.{self.domain.lstrip('.')}"
        return f"BrowserCookie({self.name}=<redacted> for {scope}{self.path})"


@dataclass(frozen=True, slots=True)
class SiteLogin:
    """A username and password the user typed for one site, after it asked (HTTP 401; D33).

    Golden rule 4: it lives in the scheduler's memory for one job and is sent only to `site`
    (an origin: scheme, host and port). It never reaches the Job, the store, a checkpoint, an
    event or a log, and `repr` shows neither the name nor the password.
    """

    site: str  # "https://files.example.com" or "http://nas.local:8080"
    username: str = field(repr=False)
    password: str = field(repr=False)

    def __repr__(self) -> str:
        return f"SiteLogin(for {self.site}, <redacted>)"


def new_job_id() -> str:
    """A random, globally unique id that can be made before the job is saved anywhere."""
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class Job:
    """One download. Change it with `transition()` and `with_progress()`, which return copies."""

    id: str
    url: str
    created_at: float
    updated_at: float
    backend: str = "http"
    state: JobState = JobState.QUEUED
    position: int = 0  # place in the queue; lower runs first
    filename: str | None = None  # None until the server or the user names it
    target_dir: str | None = None  # None = the download folder, pinned at the first start
    # True while the folder is Moltrex's choice and the finished file may still be sorted into a
    # per-type subfolder (if auto-organise is on then; D30). A folder the user picked never is.
    organise: bool = False
    speed_limit: int = 0  # this download's own limit in KiB/s, on top of the total; 0 = none
    size_total: int | None = None  # None = the server didn't say
    size_done: int = 0
    request: RequestInfo = field(default_factory=RequestInfo)
    error: JobError | None = None  # set exactly when state is FAILED
    backend_state: bytes | None = None  # opaque to everyone but the backend (D5)

    @classmethod
    def create(cls, url: str, *, now: float, **fields: object) -> Self:
        """A brand-new queued job with a fresh id."""
        return cls(id=new_job_id(), url=url, created_at=now, updated_at=now, **fields)  # type: ignore[arg-type]

    def can_transition(self, to: JobState) -> bool:
        return to in TRANSITIONS[self.state]

    def transition(self, to: JobState, *, now: float, error: JobError | None = None) -> Self:
        """Move to state `to`. FAILED needs an `error`; any other state clears the old one."""
        if not self.can_transition(to):
            raise IllegalTransitionError(f"job {self.id}: {self.state} -> {to} is not allowed")
        if (to is JobState.FAILED) != (error is not None):
            raise ValueError("an error must be given when (and only when) moving to FAILED")
        return replace(self, state=to, error=error, updated_at=now)

    def with_progress(self, size_done: int, size_total: int | None, *, now: float) -> Self:
        """Record bytes downloaded so far. A total of None keeps the one we already know."""
        if size_done < 0:
            raise ValueError("size_done can't be negative")
        total = self.size_total if size_total is None else size_total
        return replace(self, size_done=size_done, size_total=total, updated_at=now)

    @property
    def fraction_done(self) -> float | None:
        """0.0 to 1.0, or None when the total size is unknown."""
        if not self.size_total:
            return None
        return min(1.0, self.size_done / self.size_total)

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_STATES
