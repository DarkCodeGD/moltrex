# SPDX-License-Identifier: GPL-3.0-or-later
"""The scheduler: which queued jobs run, running them through their backend, and recording
every outcome (D2, D5, golden rules 2 and 3).

Everything here runs on the core's asyncio loop, so there's no locking. Correctness comes from
one discipline instead:

    change the in-memory job synchronously  →  await the store write  →  announce the event

The in-memory change happens before any `await`, so no other coroutine can act on a stale
state (the scheduler can't start a job that was paused a moment ago). The write goes through
the FIFO `StoreWorker`, so the disk always ends on the newest snapshot. The event fires after
the write, so whatever a subscriber sees is already safe on disk (golden rule 3).

**Two tasks per running job.** The *inner* task is the backend's `download()` (with its
retries). Pausing, removing and shutting down cancel only that. The *supervisor* is never
cancelled: it waits for the inner task, reads how it ended and records the result. If a pause
and a successful finish happen at the same moment, the outcome wins: the job is DONE, not
"paused" with a file that has already been renamed into place.

Queue rules, deliberately boring:

* Up to `downloads.max_simultaneous` jobs run, picked by queue order (`position`, then age).
* Lowering the limit lets running downloads finish; it never interrupts one. Raising it starts
  more right away. Reordering never stops a running job either (no preemption).
* A retryable failure is retried `connections.retries` times with exponential backoff (1 s, 2 s,
  4 s ... capped at 60 s), resuming from the latest checkpoint each time.
* The per-website connection cap lives in `HostLimiter`, shared with the backends. The
  scheduler only keeps its limit in sync with the settings.
"""

from __future__ import annotations

import asyncio
import enum
import errno
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from moltrex.core.clock import Clock
from moltrex.core.downloader import (
    Capabilities,
    Downloader,
    DownloadError,
    DownloadResult,
    DownloadTask,
    LoginRequiredError,
    ManagedBackend,
)
from moltrex.core.errors import InvalidActionError, UnknownJobError
from moltrex.core.events import (
    CoreEvent,
    EventBus,
    JobAdded,
    JobChanged,
    JobProgress,
    JobRemoved,
    JobRetrying,
    LoginNeeded,
    QueueReordered,
)
from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, Job, JobError, JobState, RequestInfo, SiteLogin
from moltrex.core.limits import HostLimiter, SpeedLimiter
from moltrex.core.organise import OrganiseRules
from moltrex.core.settings import Settings
from moltrex.core.store import StoreWorker
from moltrex.core.words import QT_TRANSLATE_NOOP

log = logging.getLogger(__name__)

PROGRESS_INTERVAL = 0.2  # seconds between JobProgress events per job (~5/s, golden rule 2)
MAX_BACKOFF = 60.0
MAX_SPEED_LIMIT = 10_000_000  # KiB/s, the same ceiling as the total limit's setting
MAX_RETRY_AFTER = 3600.0  # a server asking for longer gets an hour, then we ask again


class _Stop(enum.Enum):
    """Why a running job's inner task was cancelled."""

    PAUSE = "pause"
    SHUTDOWN = "shutdown"
    REMOVE = "remove"


@dataclass
class _Meter:
    """Progress throttle + smoothed speed for one running job."""

    sent_at: float | None = None
    sent_done: int | None = None
    speed: float = 0.0

    def due(self, now: float, done: int, total: int | None) -> bool:
        finished = total is not None and done >= total
        # tiny tolerance: 4 x 0.05 s sums to 0.19999... in floating point, which would
        # quietly turn 5 updates/s into 4
        elapsed = now - self.sent_at if self.sent_at is not None else PROGRESS_INTERVAL
        return finished or elapsed >= PROGRESS_INTERVAL - 1e-6

    def mark_sent(self, now: float, done: int) -> None:
        if self.sent_at is not None and self.sent_done is not None and now > self.sent_at:
            instant = max(0, done - self.sent_done) / (now - self.sent_at)
            # exponential smoothing: the number in the UI doesn't jitter with every packet
            self.speed = instant if self.speed == 0 else 0.5 * self.speed + 0.5 * instant
        self.sent_at, self.sent_done = now, done


@dataclass
class _Running:
    inner: asyncio.Task[DownloadResult]
    supervisor: asyncio.Task[None] | None = None
    stop: _Stop | None = None
    meter: _Meter = field(default_factory=_Meter)


class Scheduler:
    def __init__(
        self,
        *,
        store: StoreWorker,
        backends: Sequence[Downloader],
        bus: EventBus,
        settings: Settings,
        default_dir: Callable[[], Path],
        clock: Clock,
        limiter: HostLimiter | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._backends = {b.name: b for b in backends}
        self._bus = bus
        self._settings = settings
        self._default_dir = default_dir
        self._clock = clock
        self.limiter = limiter or HostLimiter(settings.connections.per_host)
        self._now = now
        self._jobs: dict[str, Job] = {}
        self._running: dict[str, _Running] = {}
        self._background: set[asyncio.Task[None]] = set()  # in-flight announcements
        # Browser cookies per job (D56): saved with the job by the store, which drops them when
        # it finishes or goes; this is the copy the downloads use, loaded again at start.
        self._cookies: dict[str, tuple[BrowserCookie, ...]] = {}
        # Logins the user typed (D33), and which site last asked, per job: memory only too.
        self._logins: dict[str, SiteLogin] = {}
        self._login_asked: dict[str, str] = {}
        self._speed: dict[str, SpeedLimiter] = {}  # the current run's own limiter per job (D39)
        self._closing = False
        self._configure_backends(settings)

    # --- lifecycle ---------------------------------------------------------------------------

    async def start(self) -> None:
        """Load the queue, recover jobs a crash left 'running', and start what can start."""
        jobs = await self._store.call(self._store.store.list_jobs)
        saved = await self._store.call(self._store.store.saved_cookies)
        now = self._now()
        for job_id, cookies in saved.items():  # ones that expired while Moltrex was closed stay out
            if live := tuple(c for c in cookies if not c.expired(now)):
                self._cookies[job_id] = live
        recovered: list[Job] = []
        for job in jobs:
            if job.state is JobState.RUNNING:  # the app died mid-download: resume from checkpoint
                job = job.transition(JobState.QUEUED, now=self._now())
                recovered.append(job)
            # VERIFYING becomes reachable with integrity checks (Phase 4), which owns its recovery.
            self._jobs[job.id] = job
        if recovered:
            await self._store.call(self._store.store.update_many, recovered)
            log.info("recovered %d interrupted download(s) after an unclean exit", len(recovered))
        self._pump()

    async def shutdown(self) -> None:
        """Stop every download with a checkpoint (they go back to QUEUED) and flush writes."""
        self._closing = True
        for run in self._running.values():
            self._cancel(run, _Stop.SHUTDOWN)
        await asyncio.gather(*(self._wait(r) for r in list(self._running.values())))
        await asyncio.gather(*self._background)
        for backend in self._backends.values():
            if isinstance(backend, ManagedBackend):
                try:
                    await backend.aclose()
                except Exception:
                    log.exception("backend %s didn't close cleanly", backend.name)

    async def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        await self.limiter.set_limit(settings.connections.per_host)
        self._configure_backends(settings)
        self._pump()  # a higher max_simultaneous starts more right away

    def _configure_backends(self, settings: Settings) -> None:
        for backend in self._backends.values():
            if isinstance(backend, ManagedBackend):
                backend.configure(settings)

    # --- queries -----------------------------------------------------------------------------

    def jobs(self) -> list[Job]:
        """Every job, in queue order."""
        return sorted(self._jobs.values(), key=lambda j: (j.position, j.created_at))

    def get(self, job_id: str) -> Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise UnknownJobError(job_id) from None

    def backend_for(self, url: str) -> Downloader | None:
        """The first registered backend that wants `url` (registration order = priority)."""
        return next((b for b in self._backends.values() if b.handles(url)), None)

    # --- commands ----------------------------------------------------------------------------

    async def add(
        self,
        job: Job,
        *,
        paused: bool | None = None,
        cookies: Sequence[BrowserCookie] = (),
    ) -> Job:
        """Append `job` to the queue. `paused=None` follows `downloads.start_paused`."""
        if job.id in self._jobs:
            raise InvalidActionError(
                QT_TRANSLATE_NOOP("Core", "That download is already in the list.")
            )
        if paused is None:
            paused = self._settings.downloads.start_paused
        position = max((j.position for j in self._jobs.values()), default=-1) + 1
        job = replace(job, position=position)
        if paused and job.state is JobState.QUEUED:
            job = job.transition(JobState.PAUSED, now=self._now())
        self._jobs[job.id] = job
        if cookies:
            self._cookies[job.id] = tuple(cookies)
        await self._store.call(self._store.store.add, job, tuple(cookies))
        self._bus.emit(JobAdded(job))
        self._pump()
        return job

    async def pause(self, job_id: str) -> Job:
        job = self.get(job_id)
        if run := self._running.get(job_id):
            self._cancel(run, _Stop.PAUSE)
            await self._wait(run)
            return self.get(job_id)
        if job.state is JobState.PAUSED:
            return job
        if job.state is not JobState.QUEUED:
            raise InvalidActionError(
                _CANT_PAUSE.get(job.state)
                or QT_TRANSLATE_NOOP("Core", "This download can't be paused.")
            )
        return await self._commit(self._set(job.transition(JobState.PAUSED, now=self._now())))

    async def log_in(self, job_id: str, username: str, password: str) -> Job:
        """Answer a site's request for a username and password (a LoginNeeded event), and try
        the download again with them. They're sent only to the site that asked (D33)."""
        self.get(job_id)  # unknown ids get the usual plain error
        site = self._login_asked.get(job_id)
        if site is None:
            raise InvalidActionError(
                QT_TRANSLATE_NOOP("Core", "This download didn't ask for a username and password.")
            )
        self._logins[job_id] = SiteLogin(site, username, password)
        return await self.resume(job_id)

    async def resume(self, job_id: str) -> Job:
        """Put a paused or failed job back in line (it keeps its checkpoint)."""
        job = self.get(job_id)
        if job.state is JobState.DONE:
            raise InvalidActionError(QT_TRANSLATE_NOOP("Core", "This download already finished."))
        if job.state not in (JobState.PAUSED, JobState.FAILED):
            return job  # already queued or running: nothing to do
        job = await self._commit(self._set(job.transition(JobState.QUEUED, now=self._now())))
        self._pump()
        return job

    async def new_link(
        self,
        job_id: str,
        url: str,
        *,
        request: RequestInfo,
        cookies: Sequence[BrowserCookie] = (),
        filename: str | None = None,
    ) -> Job:
        """Continue a stopped download from `url`, a fresh link to the same file (D73): its old
        one expired. Everything downloaded stays. Whether it really is the same file is the
        backend's to check on resume, as after any pause (size, ETag, Last-Modified)."""
        job = self.get(job_id)
        if job.state not in (JobState.FAILED, JobState.PAUSED):
            raise InvalidActionError(
                QT_TRANSLATE_NOOP("Core", "This download doesn't need a new link.")
            )
        job = self._set(
            replace(
                job.transition(JobState.QUEUED, now=self._now()),
                url=url,
                request=replace(request, page=request.page or job.request.page),
                filename=job.filename or filename,
            )
        )
        self._cookies.pop(job_id, None)  # the old link's: the browser just sent today's
        if cookies:
            self._cookies[job_id] = tuple(cookies)
        await self._store.call(self._store.store.relink, job, tuple(cookies))
        self._bus.emit(JobChanged(job))
        self._pump()
        return job

    async def restart(self, job_id: str) -> Job:
        """Start over from byte 0: the partial data is deleted and the job queued again. For a
        file that changed on the server, a bad range, or a user who just wants a clean run."""
        job = await self._stopped(job_id)
        if job.state is JobState.DONE:
            raise InvalidActionError(QT_TRANSLATE_NOOP("Core", "This download already finished."))
        await self._discard(job)
        if job.state is not JobState.QUEUED:
            job = job.transition(JobState.QUEUED, now=self._now())  # clears a FAILED's error
        job = await self._commit(self._set(self._from_zero(job)))
        self._pump()
        return job

    async def change_folder(self, job_id: str, folder: str) -> Job:
        """Download into `folder` instead (the drive is full, or not writable). The partial
        data is deleted, not moved: copying gigabytes across drives is the last thing a full
        drive needs (D37). The folder is the user's choice, so the file isn't sorted (D30). A
        paused job stays paused; anything else is queued again."""
        if not Path(folder).is_absolute():
            raise InvalidActionError(QT_TRANSLATE_NOOP("Core", "Choose a folder by its full path."))
        job = await self._stopped(job_id)
        if job.state is JobState.DONE:
            raise InvalidActionError(QT_TRANSLATE_NOOP("Core", "This download already finished."))
        await self._discard(job)
        if job.state is JobState.FAILED:
            job = job.transition(JobState.QUEUED, now=self._now())  # clears its error
        fresh = replace(self._from_zero(job), target_dir=str(Path(folder)), organise=False)
        job = await self._commit(self._set(fresh))
        self._pump()  # a paused job stays paused: the pump only starts queued ones
        return job

    async def set_speed_limit(self, job_id: str, kib_per_s: int) -> Job:
        """Limit this download to `kib_per_s` (0 = only the total limit applies). Saved with the
        job, and felt by a running download within a tenth of a second."""
        if not 0 <= kib_per_s <= MAX_SPEED_LIMIT:
            raise InvalidActionError(
                QT_TRANSLATE_NOOP(
                    "Core", "A speed limit is a number of KiB/s from 0 (no limit) up."
                )
            )
        job = self.get(job_id)
        if job.state is JobState.DONE:
            raise InvalidActionError(QT_TRANSLATE_NOOP("Core", "This download already finished."))
        job = await self._commit(
            self._set(replace(job, speed_limit=kib_per_s, updated_at=self._now()))
        )
        if (limiter := self._speed.get(job_id)) is not None:
            limiter.set_rate(kib_per_s * 1024)
        return job

    async def remove(self, job_id: str) -> None:
        """Take a job off the list. Unfinished: stop it and delete its partial data.
        Finished: the file stays where it is; only the entry goes."""
        job = self.get(job_id)
        if run := self._running.get(job_id):
            self._cancel(run, _Stop.REMOVE)
            await self._wait(run)  # the supervisor does the removal
            return
        await self._forget(job)

    async def forget_finished(self, job_ids: Sequence[str]) -> list[str]:
        """Take finished jobs off the list in one store write ("Clear history"). An id that's
        gone or no longer finished (started over meanwhile) is skipped. Returns the ids that
        went."""
        gone = [
            job_id
            for job_id in dict.fromkeys(job_ids)
            if (job := self._jobs.get(job_id)) is not None and job.state is JobState.DONE
        ]
        if not gone:
            return []
        for job_id in gone:
            del self._jobs[job_id]  # its secrets went when it finished (golden rule 4)
        await self._store.call(self._store.store.delete_many, gone)
        for job_id in gone:
            self._bus.emit(JobRemoved(job_id))
        return gone

    async def reorder(self, order: Sequence[str]) -> None:
        """Set the whole queue order. `order` must list every job id exactly once."""
        if len(order) != len(self._jobs) or set(order) != self._jobs.keys():
            raise InvalidActionError(
                QT_TRANSLATE_NOOP("Core", "The new order must include every download exactly once.")
            )
        changed: list[Job] = []
        for position, job_id in enumerate(order):
            job = self._jobs[job_id]
            if job.position != position:
                job = replace(job, position=position, updated_at=self._now())
                self._jobs[job_id] = job
                changed.append(job)
        if changed:
            await self._store.call(self._store.store.update_many, changed)
        self._bus.emit(QueueReordered(tuple(order)))
        self._pump()

    async def move(self, job_ids: Sequence[str], index: int) -> None:
        """Move a selection (kept in its current order) to `index` in the queue. Drag & drop,
        "move to top" (index 0) and "move to bottom" (a large index) are all this."""
        for job_id in job_ids:
            self.get(job_id)
        moving = [j.id for j in self.jobs() if j.id in set(job_ids)]
        rest = [j.id for j in self.jobs() if j.id not in set(job_ids)]
        index = max(0, min(index, len(rest)))
        await self.reorder([*rest[:index], *moving, *rest[index:]])

    # --- the queue pump ----------------------------------------------------------------------

    def _pump(self) -> None:
        """Start queued jobs until the simultaneous limit is reached. Synchronous on purpose:
        the decision and the in-memory RUNNING mark happen with no `await` in between."""
        if self._closing:
            return
        free = self._settings.downloads.max_simultaneous - len(self._running)
        for job in self.jobs():
            if free <= 0:
                break
            if job.state is JobState.QUEUED and job.id not in self._running:
                self._launch(job)
                free -= 1

    def _launch(self, job: Job) -> None:
        job = job.transition(JobState.RUNNING, now=self._now())
        if job.target_dir is None:
            # Pin the folder at the first start, in the same write as RUNNING: the .part file
            # lives there, so a resume after a pause or a crash must look there too, even if
            # the download-folder setting changed in between.
            job = replace(
                job,
                target_dir=str(self._default_dir()),
                organise=True,  # Moltrex chose the folder, so it may sort the file (D30)
            )
        self._jobs[job.id] = job
        written = self._store.call(self._store.store.update, job)  # queued now, in order
        run = _Running(
            inner=asyncio.create_task(self._attempts(job, written), name=f"download-{job.id}")
        )
        self._running[job.id] = run
        run.supervisor = asyncio.create_task(self._supervise(job.id, run), name=f"sv-{job.id}")

    async def _attempts(self, job: Job, written: Awaitable[None]) -> DownloadResult:
        """The cancellable part: announce RUNNING, then download, retrying what's retryable."""
        await written
        self._bus.emit(JobChanged(job))
        backend = self._backends.get(job.backend)
        if backend is None:
            raise DownloadError(
                JobError(ErrorKind.BACKEND_MISSING, f"no backend named {job.backend!r}"),
                retryable=False,
            )
        events = _JobEvents(self, job.id)
        attempt = 0
        while True:
            task = self._task_for(self.get(job.id))
            try:
                await asyncio.to_thread(task.dest_dir.mkdir, parents=True, exist_ok=True)
            except OSError as exc:
                raise DownloadError(
                    JobError(_folder_error(exc), f"can't create the download folder: {exc}"),
                    retryable=False,
                ) from exc
            try:
                return await backend.download(task, events)
            except DownloadError as exc:
                if not exc.retryable or attempt >= self._settings.connections.retries:
                    raise
                attempt += 1
                delay = min(MAX_BACKOFF, 2.0 ** (attempt - 1))
                if exc.retry_after is not None:  # the server said how long: never sooner
                    delay = max(delay, min(exc.retry_after, MAX_RETRY_AFTER))
                log.info("job %s: %s; retry %d in %.0f s", job.id, exc.error.kind, attempt, delay)
                self._bus.emit(JobRetrying(job.id, exc.error, delay, attempt))
                await self._clock.sleep(delay)

    async def _supervise(self, job_id: str, run: _Running) -> None:
        """Never cancelled: waits for the inner task and records how it ended."""
        await asyncio.wait([run.inner])
        job = self._jobs[job_id]
        self._flush_progress(job, run)
        now = self._now()
        try:
            if not run.inner.cancelled() and run.inner.exception() is None:
                # Done, even if a pause, quit or remove arrived at the very end: the backend
                # had already moved the file into place (the commit point, see downloader.py).
                result = run.inner.result()
                done = replace(
                    job.transition(JobState.DONE, now=now),
                    filename=result.path.name,
                    target_dir=str(result.path.parent),
                    organise=False,  # sorted (or never to be): its folder is final now
                    size_done=result.size,
                    size_total=job.size_total or result.size,
                    backend_state=None,  # nothing left to resume
                )
                if run.stop is _Stop.REMOVE:  # as for any finished job: the entry goes, the
                    del self._running[job_id]  # file stays
                    await self._forget(done)
                    return
                await self._settle(done)
            elif run.inner.cancelled():
                stop = run.stop or _Stop.SHUTDOWN  # a cancel nobody asked for: keep it safe
                if stop is _Stop.REMOVE:
                    del self._running[job_id]
                    await self._forget(job)
                    return
                target = JobState.PAUSED if stop is _Stop.PAUSE else JobState.QUEUED
                await self._settle(job.transition(target, now=now))
            else:
                exc = run.inner.exception()
                if isinstance(exc, DownloadError):
                    error = exc.error
                else:  # a backend bug: say so plainly, keep the details for the log
                    log.error("job %s: unexpected backend error", job_id, exc_info=exc)
                    error = JobError(ErrorKind.INTERNAL, repr(exc))
                await self._settle(job.transition(JobState.FAILED, now=now, error=error))
                if isinstance(exc, LoginRequiredError):  # announced after FAILED is on disk
                    self._login_asked[job_id] = exc.site
                    self._bus.emit(LoginNeeded(job_id, exc.site, exc.realm, exc.rejected))
        finally:
            self._running.pop(job_id, None)
            self._pump()

    async def _settle(self, job: Job) -> None:
        """Record how a running job ended. It leaves `_running` first, so while the write is in
        flight the job is already "not running" with its final state in memory."""
        self._running.pop(job.id, None)
        if job.state is JobState.DONE:
            self._forget_secrets(job.id)  # finished: cookies and logins are no longer needed
        await self._commit(self._set(job))

    # --- helpers -----------------------------------------------------------------------------

    async def _stopped(self, job_id: str) -> Job:
        """The job, paused first if it's running (it may finish instead: see D36)."""
        job = self.get(job_id)
        if run := self._running.get(job_id):
            self._cancel(run, _Stop.PAUSE)
            await self._wait(run)
            job = self.get(job_id)
        return job

    async def _discard(self, job: Job) -> None:
        """Delete the job's partial data. A failure is logged, not raised: the fresh start
        writes the partial file from scratch anyway."""
        if backend := self._backends.get(job.backend):
            try:
                await backend.discard(self._task_for(job))
            except Exception:
                log.exception("job %s: couldn't delete partial data", job.id)

    def _from_zero(self, job: Job) -> Job:
        """`job` with nothing downloaded: no resume point, no progress."""
        return replace(
            job, backend_state=None, size_done=0, size_total=None, updated_at=self._now()
        )

    def _forget_secrets(self, job_id: str) -> None:
        """Golden rule 4: a job that's done or gone keeps no cookies and no login. (Its speed
        limiter goes too: nothing left to limit.)"""
        self._cookies.pop(job_id, None)
        self._logins.pop(job_id, None)
        self._speed.pop(job_id, None)
        self._login_asked.pop(job_id, None)

    def _set(self, job: Job) -> Job:
        """Update the in-memory job. Always synchronous, always before the matching write."""
        self._jobs[job.id] = job
        return job

    async def _commit(self, job: Job) -> Job:
        """Persist this snapshot, then announce it (golden rule 3). Memory was set already."""
        await self._store.call(self._store.store.update, job)
        self._bus.emit(JobChanged(job))
        return job

    async def _announce_when_written(self, written: Awaitable[None], event: CoreEvent) -> None:
        await written
        self._bus.emit(event)

    async def _forget(self, job: Job) -> None:
        del self._jobs[job.id]
        self._forget_secrets(job.id)
        if job.state is not JobState.DONE:
            await self._discard(job)
        await self._store.call(self._store.store.delete, job.id)
        self._bus.emit(JobRemoved(job.id))

    def _cancel(self, run: _Running, stop: _Stop) -> None:
        if run.stop is None:
            run.stop = stop
        run.inner.cancel()

    @staticmethod
    async def _wait(run: _Running) -> None:
        assert run.supervisor is not None  # noqa: S101 - set right after creation in _launch
        await asyncio.shield(run.supervisor)  # our caller being cancelled mustn't cancel it

    def _organise_rules(self) -> OrganiseRules | None:
        """The current rules, or None while the user has auto-organise switched off."""
        return self._settings.organise.rules() if self._settings.downloads.organise else None

    def _task_for(self, job: Job) -> DownloadTask:
        return DownloadTask(
            job_id=job.id,
            url=job.url,
            dest_dir=Path(job.target_dir) if job.target_dir else self._default_dir(),
            filename=job.filename,
            request=job.request,
            resume_state=job.backend_state,
            cookies=self._cookies.get(job.id, ()),
            login=self._logins.get(job.id),
            organise=self._organise_rules() if job.organise else None,
            speed=self._speed_for(job),
        )

    def _speed_for(self, job: Job) -> SpeedLimiter:
        """A limiter for this run of the job, at its saved limit (D39), remembered so that
        `set_speed_limit` reaches the running download at once. Unlimited ones cost nothing."""
        limiter = self._speed[job.id] = SpeedLimiter(self._clock, job.speed_limit * 1024)
        return limiter

    def _flush_progress(self, job: Job, run: _Running) -> None:
        """The last progress event always goes out, even if the throttle swallowed it."""
        if run.meter.sent_done != job.size_done and run.meter.sent_at is not None:
            self._bus.emit(JobProgress(job.id, job.size_done, job.size_total, run.meter.speed))
            run.meter.sent_done = job.size_done

    def _spawn(self, coro: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)  # keep a reference so it isn't garbage-collected mid-flight
        task.add_done_callback(self._background.discard)

    # --- events from a running backend (via _JobEvents) ---------------------------------------

    def _on_metadata(self, job_id: str, filename: str | None, size_total: int | None) -> None:
        if job_id not in self._running:
            return
        job = self._jobs[job_id]
        new = replace(
            job,
            filename=filename or job.filename,
            size_total=size_total if size_total is not None else job.size_total,
        )
        if new != job:
            new = self._set(replace(new, updated_at=self._now()))
            written = self._store.call(self._store.store.update, new)  # joins the FIFO now
            self._spawn(self._announce_when_written(written, JobChanged(new)))

    def _on_progress(self, job_id: str, size_done: int, size_total: int | None) -> None:
        if (run := self._running.get(job_id)) is None:
            return
        job = self._jobs[job_id].with_progress(size_done, size_total, now=self._now())
        self._jobs[job_id] = job
        now = self._clock.monotonic()
        if run.meter.due(now, job.size_done, job.size_total):
            run.meter.mark_sent(now, job.size_done)
            self._bus.emit(JobProgress(job_id, job.size_done, job.size_total, run.meter.speed))

    def _on_checkpoint(self, job_id: str, state: bytes) -> None:
        if job_id not in self._running:
            return
        job = replace(self._jobs[job_id], backend_state=state, updated_at=self._now())
        self._jobs[job_id] = job
        self._store.submit(self._store.store.update, job)  # durable progress, not announced


class _JobEvents:
    """The `DownloadEvents` a backend sees for one job; forwards into the scheduler."""

    def __init__(self, scheduler: Scheduler, job_id: str) -> None:
        self._scheduler = scheduler
        self._job_id = job_id

    def metadata(
        self, *, filename: str | None, size_total: int | None, capabilities: Capabilities
    ) -> None:
        del capabilities  # surfaced to the UI once Phase 2 shows "resumable: no" warnings
        self._scheduler._on_metadata(self._job_id, filename, size_total)  # pyright: ignore[reportPrivateUsage]

    def progress(self, size_done: int, size_total: int | None = None) -> None:
        self._scheduler._on_progress(self._job_id, size_done, size_total)  # pyright: ignore[reportPrivateUsage]

    def checkpoint(self, state: bytes) -> None:
        self._scheduler._on_checkpoint(self._job_id, state)  # pyright: ignore[reportPrivateUsage]


_CANT_PAUSE = {
    JobState.DONE: QT_TRANSLATE_NOOP("Core", "This download already finished."),
    JobState.FAILED: QT_TRANSLATE_NOOP(
        "Core", "This download isn't running (it stopped with an error)."
    ),
    JobState.VERIFYING: QT_TRANSLATE_NOOP(
        "Core", "This download is being checked and can't be paused."
    ),
}


def _folder_error(exc: OSError) -> ErrorKind:
    """Why the download folder couldn't be created, as the user can act on it."""
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return ErrorKind.PERMISSION
    if exc.errno == errno.ENOSPC:
        return ErrorKind.DISK_FULL
    return ErrorKind.DISK
