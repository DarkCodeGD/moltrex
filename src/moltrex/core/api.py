# SPDX-License-Identifier: GPL-3.0-or-later
"""`CoreAPI`: the single entry point to the engine (D2, golden rule 2).

The Qt window (Phase 2), the browser bridge (Phase 3), plugins (Phase 5) and the tests all
drive Moltrex through this class and nothing else. Commands go in as method calls; what happened
comes back out as events (`subscribe`). It's the front desk of a hotel: guests never walk into
the kitchen (the scheduler) or the cellar (the store), they ask the desk and get told when their
order is ready.

Every method is a coroutine that runs on the core's asyncio loop. Code on another thread doesn't
call them directly; it goes through `CoreRunner.call(CoreAPI.pause, job_id)`, which hands the
call to the loop and returns a Future.

Errors raised here are `CoreError`s (or `InvalidSettingError`) with plain sentences, ready to
show the user as they are.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from moltrex.core.clock import Clock, SystemClock
from moltrex.core.downloader import Downloader
from moltrex.core.errors import InvalidActionError, TrashError, UnsupportedUrlError
from moltrex.core.events import EventBus, SettingsChanged, Subscriber
from moltrex.core.filenames import sanitise
from moltrex.core.job import BrowserCookie, Job, JobState, RequestInfo
from moltrex.core.limits import HostLimiter
from moltrex.core.organise import CATEGORIES
from moltrex.core.redact import redact_url
from moltrex.core.scheduler import Scheduler
from moltrex.core.settings import Settings, with_changes
from moltrex.core.store import JobStore, StoreWorker
from moltrex.core.words import QT_TRANSLATE_NOOP

log = logging.getLogger(__name__)

#: Moves one file to the system's Trash, raising OSError if it can't (the composition root
#: passes the platform's; golden rule 8). None: this system has no Trash Moltrex can use.
Trash = Callable[[Path], None]


class CoreAPI:
    """Build one with `await CoreAPI.open(...)`; finish with `await api.shutdown()`."""

    def __init__(
        self,
        *,
        scheduler: Scheduler,
        worker: StoreWorker,
        bus: EventBus,
        settings: Settings,
        save_settings: Callable[[Settings], None],
        download_dir: Callable[[], Path],
        trash: Trash | None = None,
    ) -> None:
        self._scheduler = scheduler
        self._download_dir = download_dir
        self._trash = trash
        self._worker = worker
        self._bus = bus
        self._settings = settings
        self._save_settings = save_settings

    @classmethod
    async def open(
        cls,
        *,
        store: JobStore,
        backends: Sequence[Downloader],
        settings: Settings,
        save_settings: Callable[[Settings], None],
        system_downloads: Path,
        clock: Clock | None = None,
        limiter: HostLimiter | None = None,
        now: Callable[[], float] = time.time,
        trash: Trash | None = None,
    ) -> CoreAPI:
        """Wire the core together, load the queue and start whatever can start.

        `system_downloads` is the OS Downloads folder (the composition root asks the platform
        layer); it's used whenever `downloads.folder` is empty. Pass the same `limiter` the
        backends were built with, so the per-website cap follows the settings. `trash` moves a
        finished file to the system's Trash (the history's "move the files to the Trash too").
        """
        worker, bus = StoreWorker(store), EventBus()
        holder: list[CoreAPI] = []  # the scheduler asks for the folder at the time it's needed

        def download_dir() -> Path:
            folder = holder[0]._settings.downloads.folder
            return Path(folder).expanduser() if folder else system_downloads

        scheduler = Scheduler(
            store=worker,
            backends=backends,
            bus=bus,
            settings=settings,
            default_dir=download_dir,
            clock=clock or SystemClock(),
            limiter=limiter,
            now=now,
        )
        api = cls(
            scheduler=scheduler,
            worker=worker,
            bus=bus,
            settings=settings,
            save_settings=save_settings,
            download_dir=download_dir,
            trash=trash,
        )
        holder.append(api)
        try:
            await scheduler.start()
        except BaseException:
            await asyncio.to_thread(worker.close)
            raise
        return api

    async def shutdown(self) -> None:
        """Checkpoint every running download, flush every write, close the store."""
        await self._scheduler.shutdown()
        await asyncio.to_thread(self._worker.close)

    # --- events ------------------------------------------------------------------------------

    def subscribe(self, callback: Subscriber) -> Callable[[], None]:
        """Get every `CoreEvent`. Safe from any thread; the callback runs on the core thread
        and must return quickly. Returns a function that unsubscribes."""
        return self._bus.subscribe(callback)

    # --- downloads ---------------------------------------------------------------------------

    async def add(
        self,
        url: str,
        *,
        filename: str | None = None,
        target_dir: str | None = None,
        category: str | None = None,
        request: RequestInfo | None = None,
        paused: bool | None = None,
        cookies: Sequence[BrowserCookie] = (),
    ) -> Job:
        """Queue a download. `paused=None` follows the `downloads.start_paused` setting.
        `cookies` (from the browser, for this download's address) are saved with it until it
        finishes or is removed (D56), and sent only where the browser would send them (D24).

        Where it goes: `target_dir` is a folder the user picked; `category` (a key of
        `CATEGORIES`, like "videos") is that category's folder inside the download folder, as
        it is right now. Either one is the user's choice, so the file isn't sorted again
        (D30). With neither, Moltrex picks the folder when the download starts and sorts the
        finished file by its type.

        `filename` may come from a website through the browser, so it's cleaned here, before
        any backend, dialog or path sees it: one plain name, never a path."""
        url = url.strip()
        backend = self._scheduler.backend_for(url)
        if backend is None:
            raise UnsupportedUrlError(url)
        if category is not None:
            if target_dir is not None:
                raise InvalidActionError(
                    QT_TRANSLATE_NOOP("Core", "Choose a folder or a category for it, not both.")
                )
            if category not in CATEGORIES:
                raise InvalidActionError(
                    QT_TRANSLATE_NOOP("Core", "Moltrex doesn't know that category.")
                )
            target_dir = str(self._download_dir() / CATEGORIES[category])
        job = Job.create(
            url,
            now=time.time(),
            backend=backend.name,
            filename=_clean_name(filename),
            target_dir=target_dir,
            request=request or RequestInfo(),
        )
        job = await self._scheduler.add(job, paused=paused, cookies=cookies)
        log.info("added %s via %s (job %s)", redact_url(url), backend.name, job.id)
        return job

    async def handles(self, url: str) -> bool:
        """Whether Moltrex can download this kind of link (before asking anyone about it)."""
        return self._scheduler.backend_for(url.strip()) is not None

    async def pause(self, job_id: str) -> Job:
        return await self._scheduler.pause(job_id)

    async def resume(self, job_id: str) -> Job:
        """Continue a paused download, or retry a failed one from where it stopped."""
        return await self._scheduler.resume(job_id)

    async def new_link(
        self,
        job_id: str,
        url: str,
        *,
        request: RequestInfo,
        cookies: Sequence[BrowserCookie] = (),
        filename: str | None = None,
    ) -> Job:
        """Continue a stopped download from a fresh link to the same file, with that link's
        cookies instead of the old one's (D73). `filename` only names a download that never
        got far enough to have a name."""
        url = url.strip()
        backend = self._scheduler.backend_for(url)
        if backend is None or backend.name != self._scheduler.get(job_id).backend:
            raise UnsupportedUrlError(url)
        job = await self._scheduler.new_link(
            job_id, url, request=request, cookies=cookies, filename=_clean_name(filename)
        )
        log.info("job %s continues from a new link: %s", job.id, redact_url(url))
        return job

    async def restart(self, job_id: str) -> Job:
        """Start a download over from zero (the error card's "Start over")."""
        return await self._scheduler.restart(job_id)

    async def change_folder(self, job_id: str, folder: str) -> Job:
        """Continue an unfinished download in another folder, starting over there (the error
        card's "Choose another folder"). `folder` is a full path."""
        return await self._scheduler.change_folder(job_id, folder)

    async def set_speed_limit(self, job_id: str, kib_per_s: int) -> Job:
        """This download's own speed limit in KiB/s, on top of the total one; 0 = none. Saved
        with the download and applied at once, even while it runs (D39)."""
        return await self._scheduler.set_speed_limit(job_id, kib_per_s)

    async def log_in(self, job_id: str, username: str, password: str) -> Job:
        """Answer a LoginNeeded event: the download tries again with this username and
        password, sent only to the site that asked. Kept in memory, never saved (D33)."""
        return await self._scheduler.log_in(job_id, username, password)

    async def cancel(self, job_id: str) -> None:
        """Stop an unfinished download for good: its partial file is deleted and the entry goes."""
        if self._scheduler.get(job_id).state is JobState.DONE:
            raise InvalidActionError(
                QT_TRANSLATE_NOOP(
                    "Core", "This download already finished; remove it from the list."
                )
            )
        await self._scheduler.remove(job_id)

    async def remove(self, job_id: str, *, trash_file: bool = False) -> None:
        """Take an entry off the list. A finished file stays on disk, or goes to the Trash with
        `trash_file`; an unfinished download is cancelled (its partial file is deleted). If the
        Trash refuses the file, the entry stays too (`TrashError`)."""
        job = self._scheduler.get(job_id)
        if trash_file and job.state is JobState.DONE and await self._to_trash([job]):
            raise TrashError(1)
        await self._scheduler.remove(job_id)

    async def clear_finished(self, *, trash_files: bool = False) -> int:
        """The history's "Clear history": take every finished download off the list, in one
        store write. With `trash_files` their files go to the Trash first; a file the Trash
        refuses keeps its entry (`TrashError` says how many, after the rest are cleared).
        Returns how many entries went."""
        finished = [j for j in self._scheduler.jobs() if j.state is JobState.DONE]
        refused: set[str] = await self._to_trash(finished) if trash_files else set()
        gone = await self._scheduler.forget_finished(
            [j.id for j in finished if j.id not in refused]
        )
        if refused:
            raise TrashError(len(refused))
        return len(gone)

    async def _to_trash(self, jobs: Sequence[Job]) -> set[str]:
        """Move these finished downloads' files to the Trash (off the loop: it's disk work).
        A file that's already gone, or was never one, is fine. Returns the ids it refused."""
        if self._trash is None:
            raise InvalidActionError(
                QT_TRANSLATE_NOOP("Core", "Moltrex can't use the Trash on this system.")
            )
        trash = self._trash

        def move_all() -> set[str]:
            refused: set[str] = set()
            for job in jobs:
                if not job.target_dir or not job.filename:
                    continue
                path = Path(job.target_dir) / job.filename
                if path.is_dir() and not path.is_symlink():
                    continue  # a folder someone put in its place is not ours to throw away
                if not (path.exists() or path.is_symlink()):
                    continue
                try:
                    trash(path)
                except OSError as exc:
                    log.warning("job %s: the Trash refused its file: %s", job.id, exc)
                    refused.add(job.id)
            return refused

        return await asyncio.to_thread(move_all)

    async def pause_all(self) -> list[Job]:
        """Pause everything that's queued or running. Finished and failed jobs are left alone."""
        active = (JobState.QUEUED, JobState.RUNNING)
        targets = [j.id for j in self._scheduler.jobs() if j.state in active]
        return list(await asyncio.gather(*(self._scheduler.pause(i) for i in targets)))

    async def resume_all(self) -> list[Job]:
        """Resume every paused job (failed ones need an explicit retry)."""
        targets = [j.id for j in self._scheduler.jobs() if j.state is JobState.PAUSED]
        return [await self._scheduler.resume(i) for i in targets]  # keeps queue order

    async def reorder(self, order: Sequence[str]) -> None:
        await self._scheduler.reorder(order)

    async def move(self, job_ids: Sequence[str], index: int) -> None:
        await self._scheduler.move(job_ids, index)

    async def list_jobs(self) -> list[Job]:
        """Every job in queue order (immutable snapshots: keep them as long as you like)."""
        return self._scheduler.jobs()

    async def get(self, job_id: str) -> Job:
        return self._scheduler.get(job_id)

    # --- settings ----------------------------------------------------------------------------

    async def get_settings(self) -> Settings:
        return self._settings

    async def update_settings(self, changes: Mapping[str, Mapping[str, object]]) -> Settings:
        """Validate (all-or-nothing), save, apply, then announce SettingsChanged.

        Raises `InvalidSettingError` listing every bad value; nothing changes in that case.
        """
        new = with_changes(self._settings, changes)
        if new == self._settings:
            return new
        await self._worker.call(self._save_settings, new)  # same FIFO thread as the queue
        self._settings = new
        await self._scheduler.apply_settings(new)
        self._bus.emit(SettingsChanged(new))
        return new


def _clean_name(filename: str | None) -> str | None:
    """None when nothing usable is left: the server's name is better than a made-up one."""
    return sanitise(filename, "") or None if filename else None
