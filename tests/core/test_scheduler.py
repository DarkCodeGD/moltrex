# SPDX-License-Identifier: GPL-3.0-or-later
"""The scheduler: limits, order, pause/resume, retries, removal, shutdown and crash recovery,
plus the two promises everything else leans on: persisted-before-announced and throttled
progress."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from moltrex.core.downloader import DownloadEvents, DownloadResult, DownloadTask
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
from moltrex.core.job import BrowserCookie, Job, JobState, RequestInfo, SiteLogin
from moltrex.core.scheduler import Scheduler
from moltrex.core.settings import Settings, with_changes
from moltrex.core.store import StoreWorker
from tests.fakes import EventLog, FakeClock, FakeDownloader, MemoryJobStore

PAYLOAD = bytes(range(256)) * 40  # 10 KiB = 10 chunks of 1 KiB


def settings(**downloads: object) -> Settings:
    return with_changes(Settings(), {"downloads": downloads}) if downloads else Settings()


@dataclass
class Rig:
    sched: Scheduler
    store: MemoryJobStore
    log: EventLog
    backend: FakeDownloader
    dl: Path
    bus: EventBus
    worker: StoreWorker
    _counter: list[int] = field(default_factory=lambda: [0])

    def job(self, **fields: object) -> Job:
        self._counter[0] += 1
        fields.setdefault("filename", f"file{self._counter[0]}.bin")
        return Job.create(f"fake://host/{self._counter[0]}", now=1.0, backend="fake", **fields)

    async def until(self, job_id: str, state: JobState) -> Job:
        """Wait until a JobChanged with `state` was announced for `job_id`."""

        def seen() -> bool:
            return any(e.job.id == job_id and e.job.state is state for e in self.log.of(JobChanged))

        await self.log.wait_for(seen)
        return self.sched.get(job_id)


RigFactory = Callable[..., Awaitable[Rig]]


@pytest.fixture
async def make_rig(tmp_path: Path, clock: FakeClock) -> AsyncIterator[RigFactory]:
    rigs: list[Rig] = []

    async def factory(
        backend: FakeDownloader | None = None,
        cfg: Settings | None = None,
        store: MemoryJobStore | None = None,
    ) -> Rig:
        store = store if store is not None else MemoryJobStore()
        backend = backend or FakeDownloader(PAYLOAD)
        bus, log, worker = EventBus(), EventLog(), StoreWorker(store)
        bus.subscribe(log)
        dl = tmp_path / "Downloads"
        sched = Scheduler(
            store=worker,
            backends=[backend],
            bus=bus,
            settings=cfg or Settings(),
            default_dir=lambda: dl,
            clock=clock,
        )
        await sched.start()
        rig = Rig(sched, store, log, backend, dl, bus, worker)
        rigs.append(rig)
        return rig

    yield factory
    for rig in rigs:
        await rig.sched.shutdown()
        rig.worker.close()


# --- the basics ---------------------------------------------------------------------------------


async def test_a_job_runs_to_done(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    done = await rig.until(job.id, JobState.DONE)
    assert (rig.dl / "Other" / "file1.bin").read_bytes() == PAYLOAD  # sorted (D30)
    assert done.size_done == done.size_total == len(PAYLOAD)
    assert done.backend_state is None and done.target_dir == str(rig.dl / "Other")
    assert rig.store.rows[job.id] == done
    kinds = [type(e).__name__ for e in rig.log.events if not isinstance(e, JobProgress)]
    assert kinds[:2] == ["JobAdded", "JobChanged"] and kinds[-1] == "JobChanged"
    assert rig.log.of(JobProgress)[-1].size_done == len(PAYLOAD)  # final progress always sent


async def test_every_announcement_is_already_on_disk(make_rig: RigFactory) -> None:
    """Golden rule 3, checked at the moment each event fires: the announced snapshot was
    already written, and per job the announcements never go back in time.

    (Not "the store holds exactly this right now": on a busy CPU the store's thread may have
    written the NEXT state before this announcement runs. Disk is then ahead of the UI for an
    instant, which is fine. The UI being ahead of disk is what the rule forbids.)"""
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=3000))
    broken: list[str] = []
    seen_at: dict[str, int] = {}  # job id -> history index of its last announced snapshot

    def check(event: CoreEvent) -> None:
        if isinstance(event, (JobAdded, JobChanged)):
            job, history = event.job, rig.store.history
            start = seen_at.get(job.id, 0)
            at = next((i for i in range(start, len(history)) if history[i] == job), None)
            if at is None:
                where = "not persisted yet" if job not in history else "older than the last one"
                broken.append(f"{type(event).__name__}({job.state}) {where}")
            else:
                seen_at[job.id] = at
        if isinstance(event, JobRemoved) and event.job_id in rig.store.rows:
            broken.append("JobRemoved announced before the delete")

    rig.bus.subscribe(check)
    a = await rig.sched.add(rig.job())
    b = await rig.sched.add(rig.job(), paused=True)
    await rig.until(a.id, JobState.DONE)  # includes one retried failure
    await rig.sched.resume(b.id)
    await rig.until(b.id, JobState.DONE)
    await rig.sched.remove(a.id)
    assert broken == []


async def test_finished_jobs_are_forgotten_in_one_write(make_rig: RigFactory) -> None:
    """Clear history: only finished jobs go, each once, with one store write for all."""
    rig = await make_rig()
    a, b = await rig.sched.add(rig.job()), await rig.sched.add(rig.job())
    paused = await rig.sched.add(rig.job(), paused=True)
    await rig.until(a.id, JobState.DONE)
    await rig.until(b.id, JobState.DONE)
    early: list[str] = []  # golden rule 3: gone from the disk before it's announced
    rig.bus.subscribe(
        lambda e: (
            early.append(e.job_id)
            if isinstance(e, JobRemoved) and e.job_id in rig.store.rows
            else None
        )
    )
    writes = rig.store.writes
    gone = await rig.sched.forget_finished([a.id, paused.id, "ghost", a.id, b.id])
    assert early == []
    assert gone == [a.id, b.id]
    assert rig.store.writes == writes + 1
    assert set(rig.store.rows) == {paused.id} and [j.id for j in rig.sched.jobs()] == [paused.id]
    assert [e.job_id for e in rig.log.of(JobRemoved)] == [a.id, b.id]
    assert (rig.dl / "Other" / "file1.bin").exists()  # forgetting an entry keeps its file
    assert await rig.sched.forget_finished([paused.id]) == []
    assert rig.store.writes == writes + 1  # nothing to forget: no write at all


async def test_unknown_ids_and_impossible_actions_have_plain_errors(make_rig: RigFactory) -> None:
    rig = await make_rig()
    with pytest.raises(UnknownJobError, match="isn't in the list"):
        await rig.sched.pause("nope")
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    with pytest.raises(InvalidActionError, match="already finished"):
        await rig.sched.pause(job.id)
    with pytest.raises(InvalidActionError, match="already finished"):
        await rig.sched.resume(job.id)
    with pytest.raises(InvalidActionError, match="already in the list"):
        await rig.sched.add(job)


@pytest.mark.parametrize(
    ("asked", "waited"),
    [
        (30.0, [30.0]),  # the server's wish beats the 1 s backoff
        (0.2, [1.0]),  # ...but never makes us faster than the backoff
        (86_400.0, [3600.0]),  # "come back tomorrow": an hour, then we ask again
    ],
)
async def test_retry_after_sets_the_wait(
    make_rig: RigFactory, clock: FakeClock, asked: float, waited: list[float]
) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=4096, retry_after=asked))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    assert clock.sleeps == waited


async def test_every_retry_is_announced_with_its_wait(make_rig: RigFactory) -> None:
    """So the UI can say "The server asked Moltrex to slow down. Trying again in 30 s"."""
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=4096, fail_times=2, retry_after=30.0))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    retries = rig.log.of(JobRetrying)
    assert [(r.job_id, r.wait, r.attempt) for r in retries] == [
        (job.id, 30.0, 1),
        (job.id, 30.0, 2),
    ]
    assert all(r.error.kind is ErrorKind.NETWORK for r in retries)


# --- per-download speed limit (D39) --------------------------------------------------------------


async def test_a_speed_limit_is_saved_and_reaches_the_download(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job(), paused=True)
    limited = await rig.sched.set_speed_limit(job.id, 256)
    assert limited.speed_limit == 256 and rig.store.rows[job.id].speed_limit == 256
    await rig.sched.resume(job.id)
    await rig.until(job.id, JobState.DONE)
    speed = rig.backend.tasks[-1].speed
    assert speed is not None and speed.rate == 256 * 1024


async def test_changing_the_limit_reaches_a_running_download_at_once(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.backend.started.wait()
    speed = rig.backend.tasks[-1].speed
    assert speed is not None and speed.rate == 0  # none yet: only the total limit applies
    await rig.sched.set_speed_limit(job.id, 100)
    assert speed.rate == 100 * 1024  # the very limiter the running download pays into
    await rig.sched.set_speed_limit(job.id, 0)
    assert speed.rate == 0
    gate.set()
    await rig.until(job.id, JobState.DONE)


@pytest.mark.parametrize("bad", [-1, 10_000_001])
async def test_impossible_speed_limits_are_refused(make_rig: RigFactory, bad: int) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job(), paused=True)
    with pytest.raises(InvalidActionError, match="KiB/s"):
        await rig.sched.set_speed_limit(job.id, bad)


async def test_a_finished_download_has_no_limit_to_set(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    with pytest.raises(InvalidActionError, match="already finished"):
        await rig.sched.set_speed_limit(job.id, 100)


# --- limits and order ---------------------------------------------------------------------------


async def test_never_more_than_max_simultaneous(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=2))
    peak = 0

    def watch(event: CoreEvent) -> None:
        nonlocal peak
        peak = max(peak, sum(j.state is JobState.RUNNING for j in rig.sched.jobs()))

    rig.bus.subscribe(watch)
    jobs = [await rig.sched.add(rig.job()) for _ in range(5)]
    await rig.until(jobs[1].id, JobState.RUNNING)
    assert [j.state for j in rig.sched.jobs()] == [JobState.RUNNING] * 2 + [JobState.QUEUED] * 3
    gate.set()
    for j in jobs:
        await rig.until(j.id, JobState.DONE)
    assert peak == 2


async def test_jobs_start_in_queue_order_and_reordering_changes_whats_next(
    make_rig: RigFactory,
) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=1))
    a, b, c = [await rig.sched.add(rig.job()) for _ in range(3)]
    await rig.until(a.id, JobState.RUNNING)
    await rig.sched.move([c.id], 0)  # c to the top: it runs next, but a is NOT interrupted
    assert [j.id for j in rig.sched.jobs()] == [c.id, a.id, b.id]
    assert rig.sched.get(a.id).state is JobState.RUNNING
    assert rig.log.of(QueueReordered)[-1].order == (c.id, a.id, b.id)
    assert [rig.store.rows[i].position for i in (c.id, a.id, b.id)] == [0, 1, 2]

    # Count real starts (a state CHANGE to running), not every RUNNING snapshot: a "name and
    # size learned" update also arrives as JobChanged(RUNNING), and on a slow disk a's can land
    # after this subscription.
    last = {j.id: j.state for j in rig.sched.jobs()}
    started: list[str] = []

    def on_change(event: CoreEvent) -> None:
        if isinstance(event, JobChanged):
            job = event.job
            if job.state is JobState.RUNNING and last.get(job.id) is not JobState.RUNNING:
                started.append(job.id)
            last[job.id] = job.state

    rig.bus.subscribe(on_change)
    gate.set()
    await rig.until(b.id, JobState.DONE)
    assert started == [c.id, b.id]


async def test_reorder_must_name_every_job_once(make_rig: RigFactory) -> None:
    rig = await make_rig(cfg=settings(start_paused=True))
    a, b = [await rig.sched.add(rig.job()) for _ in range(2)]
    for bad in ([a.id], [a.id, a.id], [a.id, b.id, "x"]):
        with pytest.raises(InvalidActionError, match="every download exactly once"):
            await rig.sched.reorder(bad)
    await rig.sched.move([b.id, a.id], 99)  # a selection keeps its own order
    assert [j.id for j in rig.sched.jobs()] == [a.id, b.id]


async def test_raising_the_limit_starts_more_right_away(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=1))
    a, b = [await rig.sched.add(rig.job()) for _ in range(2)]
    await rig.until(a.id, JobState.RUNNING)
    await rig.sched.apply_settings(settings(max_simultaneous=2))
    await rig.until(b.id, JobState.RUNNING)
    gate.set()


async def test_per_host_limit_follows_settings(make_rig: RigFactory) -> None:
    rig = await make_rig()
    assert rig.sched.limiter.limit == 16
    await rig.sched.apply_settings(with_changes(Settings(), {"connections": {"per_host": 4}}))
    assert rig.sched.limiter.limit == 4


async def test_start_paused_setting_and_explicit_override(make_rig: RigFactory) -> None:
    rig = await make_rig(cfg=settings(start_paused=True))
    held = await rig.sched.add(rig.job())
    go = await rig.sched.add(rig.job(), paused=False)
    assert held.state is JobState.PAUSED
    await rig.until(go.id, JobState.DONE)
    assert rig.sched.get(held.id).state is JobState.PAUSED and rig.backend.runs == 1


# --- pause / resume -----------------------------------------------------------------------------


async def test_pause_keeps_the_checkpoint_and_resume_continues(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.backend.started.wait()
    paused = await rig.sched.pause(job.id)
    assert paused.state is JobState.PAUSED
    assert paused.backend_state is not None and json.loads(paused.backend_state)["offset"] == 1024
    assert rig.store.rows[job.id] == paused  # the checkpoint is on disk, not just in memory
    assert paused.size_done == 1024

    gate.set()
    await rig.sched.resume(job.id)
    await rig.until(job.id, JobState.DONE)
    assert (rig.dl / "Other" / "file1.bin").read_bytes() == PAYLOAD  # sorted (D30)
    assert rig.backend.bytes_served == len(PAYLOAD)  # nothing downloaded twice
    assert rig.backend.runs == 2


async def test_pausing_a_queued_job_stops_it_from_starting(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=1))
    a, b = [await rig.sched.add(rig.job()) for _ in range(2)]
    assert (await rig.sched.pause(b.id)).state is JobState.PAUSED
    assert (await rig.sched.pause(b.id)).state is JobState.PAUSED  # idempotent
    gate.set()
    await rig.until(a.id, JobState.DONE)
    await asyncio.sleep(0)
    assert rig.sched.get(b.id).state is JobState.PAUSED and rig.backend.runs == 1


async def test_pause_racing_a_finish_records_done(make_rig: RigFactory, tmp_path: Path) -> None:
    """If the download completes in the same instant the user hits pause, the outcome wins."""
    finished = asyncio.Event()

    class Instant(FakeDownloader):
        async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
            result = await super().download(task, events)
            finished.set()  # wakes the test before the supervisor has recorded anything
            return result

    rig = await make_rig(Instant(b"tiny"))
    job = await rig.sched.add(rig.job())
    await finished.wait()
    assert rig.store.rows[job.id].state is JobState.RUNNING  # not settled yet: a real race
    assert (await rig.sched.pause(job.id)).state is JobState.DONE
    del tmp_path


# --- the commit point: a cancel during the final move (D5) -------------------------------------


async def commit_point_rig(make_rig: RigFactory) -> tuple[Rig, Job]:
    """A job whose file is being moved into place, with the move held open."""
    rig = await make_rig(FakeDownloader(PAYLOAD, move_gate=asyncio.Event()))
    job = await rig.sched.add(rig.job())
    await rig.backend.moving.wait()
    return rig, job


async def test_a_pause_during_the_final_move_ends_done(make_rig: RigFactory) -> None:
    """Pausing then would leave a job whose .part is gone, and resuming it re-downloaded
    everything as "file1 (1).bin" (found at the Phase 1 gate)."""
    rig, job = await commit_point_rig(make_rig)
    after = await rig.sched.pause(job.id)
    assert after.state is JobState.DONE and after.backend_state is None
    assert rig.store.rows[job.id].state is JobState.DONE
    assert sorted(p.name for p in rig.dl.rglob("*") if p.is_file()) == ["file1.bin"]
    assert rig.backend.runs == 1


async def test_a_remove_during_the_final_move_keeps_the_file(make_rig: RigFactory) -> None:
    """As for any finished download: the entry goes, the file stays."""
    rig, job = await commit_point_rig(make_rig)
    await rig.sched.remove(job.id)
    assert job.id not in rig.store.rows
    assert any(isinstance(e, JobRemoved) and e.job_id == job.id for e in rig.log.events)
    assert (rig.dl / "Other" / "file1.bin").read_bytes() == PAYLOAD


async def test_quitting_during_the_final_move_records_done(make_rig: RigFactory) -> None:
    rig, job = await commit_point_rig(make_rig)
    await rig.sched.shutdown()
    assert rig.store.rows[job.id].state is JobState.DONE


# --- start over, another folder (the error card's Fix buttons, D37) ------------------------------


async def test_restart_deletes_the_partial_data_and_starts_from_zero(make_rig: RigFactory) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=4096, retryable=False))
    job = await rig.sched.add(rig.job())
    failed = await rig.until(job.id, JobState.FAILED)
    assert failed.backend_state is not None  # a resume point exists...

    again = await rig.sched.restart(job.id)
    assert again.error is None and again.backend_state is None and again.size_done == 0
    assert rig.backend.discarded == [job.id]
    await rig.until(job.id, JobState.DONE)
    assert rig.backend.tasks[-1].resume_state is None  # ...and it was not used
    assert rig.backend.bytes_served == 4096 + len(PAYLOAD)  # everything fetched again
    assert (rig.dl / "Other" / "file1.bin").read_bytes() == PAYLOAD


async def test_restart_stops_a_running_job_first(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.backend.started.wait()
    gate.set()
    await rig.sched.restart(job.id)
    await rig.until(job.id, JobState.DONE)
    assert rig.backend.tasks[-1].resume_state is None


async def test_finished_downloads_cant_restart_or_move(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    with pytest.raises(InvalidActionError, match="already finished"):
        await rig.sched.restart(job.id)
    with pytest.raises(InvalidActionError, match="already finished"):
        await rig.sched.change_folder(job.id, str(rig.dl / "elsewhere"))


async def test_change_folder_starts_over_there_unsorted(make_rig: RigFactory) -> None:
    """The drive was full: the user picks another one. Their folder, so no "Other/" (D30)."""
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=4096, retryable=False))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.FAILED)
    old_part = rig.backend.part_path(rig.backend.tasks[-1])
    assert old_part.exists()

    usb = rig.dl.parent / "usb"
    moved = await rig.sched.change_folder(job.id, str(usb))
    assert moved.target_dir == str(usb) and not moved.organise and moved.error is None
    assert not old_part.exists()  # the partial data on the full drive is gone
    await rig.until(job.id, JobState.DONE)
    assert (usb / "file1.bin").read_bytes() == PAYLOAD


async def test_change_folder_keeps_a_paused_job_paused(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job(), paused=True)
    moved = await rig.sched.change_folder(job.id, str(rig.dl.parent / "other"))
    assert moved.state is JobState.PAUSED
    assert rig.backend.runs == 0


async def test_change_folder_needs_a_full_path(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job(), paused=True)
    with pytest.raises(InvalidActionError, match="full path"):
        await rig.sched.change_folder(job.id, "relative/folder")


# --- failures and retries -----------------------------------------------------------------------


async def test_retryable_failures_back_off_and_resume(
    make_rig: RigFactory, clock: FakeClock
) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=4096, fail_times=3))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    assert clock.sleeps == [1.0, 2.0, 4.0]
    assert rig.backend.bytes_served == len(PAYLOAD)  # each retry resumed from the checkpoint


async def test_out_of_retries_fails_with_the_backends_message(
    make_rig: RigFactory, clock: FakeClock
) -> None:
    cfg = with_changes(Settings(), {"connections": {"retries": 1}})
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=0, fail_times=9), cfg)
    job = await rig.sched.add(rig.job())
    failed = await rig.until(job.id, JobState.FAILED)
    assert failed.error is not None and failed.error.kind == "network"
    assert failed.error.message == "The connection dropped."
    assert clock.sleeps == [1.0]


async def test_permanent_failures_are_not_retried(make_rig: RigFactory, clock: FakeClock) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=0, retryable=False))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.FAILED)
    assert clock.sleeps == [] and rig.backend.runs == 1


async def test_backoff_is_capped(make_rig: RigFactory, clock: FakeClock) -> None:
    cfg = with_changes(Settings(), {"connections": {"retries": 9}})
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=0, fail_times=9), cfg)
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    assert clock.sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]


async def test_failed_job_can_be_retried(make_rig: RigFactory) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=2048, retryable=False))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.FAILED)
    requeued = await rig.sched.resume(job.id)
    assert requeued.error is None
    done = await rig.until(job.id, JobState.DONE)
    assert done.error is None and rig.backend.bytes_served == len(PAYLOAD)


async def test_a_buggy_backend_fails_the_job_not_the_app(
    make_rig: RigFactory, caplog: pytest.LogCaptureFixture
) -> None:
    class Buggy(FakeDownloader):
        async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
            raise ZeroDivisionError("oops")

    rig = await make_rig(Buggy(PAYLOAD))
    with caplog.at_level(logging.ERROR):
        job = await rig.sched.add(rig.job())
        failed = await rig.until(job.id, JobState.FAILED)
    assert failed.error is not None and failed.error.kind == "internal"
    assert "went wrong inside Moltrex" in failed.error.message
    assert "unexpected backend error" in caplog.text
    other = await rig.sched.add(rig.job())  # the scheduler is still alive
    await rig.until(other.id, JobState.FAILED)


async def test_job_for_a_missing_backend_fails_plainly(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(replace(rig.job(), backend="torrent"))
    failed = await rig.until(job.id, JobState.FAILED)
    assert failed.error is not None and failed.error.kind == "backend_missing"


# --- removal ------------------------------------------------------------------------------------


async def test_removing_a_running_job_deletes_its_partial_file(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.backend.started.wait()
    assert (rig.dl / "file1.bin.part").exists()
    await rig.sched.remove(job.id)
    assert not (rig.dl / "file1.bin.part").exists()
    assert job.id not in rig.store.rows and rig.sched.jobs() == []
    assert rig.log.of(JobRemoved) == [JobRemoved(job.id)]


async def test_removing_a_finished_job_keeps_the_file(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    await rig.sched.remove(job.id)
    assert (rig.dl / "Other" / "file1.bin").read_bytes() == PAYLOAD  # sorted (D30)
    assert rig.store.rows == {}


# --- shutdown and crash recovery ----------------------------------------------------------------


async def test_shutdown_checkpoints_and_the_next_start_resumes(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    store = MemoryJobStore()
    first = await make_rig(FakeDownloader(PAYLOAD, gate=gate), store=store)
    job = await first.sched.add(first.job())
    await first.backend.started.wait()
    await first.sched.shutdown()
    saved = store.rows[job.id]
    assert saved.state is JobState.QUEUED and saved.backend_state is not None

    second = await make_rig(FakeDownloader(PAYLOAD), store=store)
    await second.until(job.id, JobState.DONE)
    assert second.backend.bytes_served == len(PAYLOAD) - 1024  # picked up at the checkpoint


async def test_jobs_a_crash_left_running_are_requeued(make_rig: RigFactory) -> None:
    crashed = Job.create("fake://x", now=1.0, backend="fake", filename="c.bin")
    crashed = crashed.transition(JobState.RUNNING, now=2.0)
    store = MemoryJobStore([crashed])
    rig = await make_rig(store=store)
    await rig.until(crashed.id, JobState.DONE)
    assert (rig.dl / "Other" / "c.bin").read_bytes() == PAYLOAD


async def test_checkpoints_reach_disk_while_running(make_rig: RigFactory) -> None:
    """A kill -9 mid-download leaves the latest periodic checkpoint on disk, not just the
    state at the last clean stop. (Round D does this with a real process kill.)"""
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate, checkpoint_every=1))
    job = await rig.sched.add(rig.job())
    await rig.backend.started.wait()
    await rig.worker.call(lambda: None)  # let queued writes land; nothing is shut down
    saved = rig.store.rows[job.id]
    assert saved.state is JobState.RUNNING
    assert saved.backend_state is not None and json.loads(saved.backend_state)["offset"] == 1024
    gate.set()


async def test_shutdown_doesnt_start_the_next_job_on_the_way_out(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    store = MemoryJobStore()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=1), store)
    a, b = [await rig.sched.add(rig.job()) for _ in range(2)]
    await rig.backend.started.wait()
    await rig.sched.shutdown()
    for _ in range(10):  # give anything wrongly launched during shutdown time to show itself
        await asyncio.sleep(0)
    await rig.worker.call(lambda: None)
    assert rig.backend.runs == 1
    assert {store.rows[a.id].state, store.rows[b.id].state} == {JobState.QUEUED}


# --- progress throttling ------------------------------------------------------------------------


async def test_progress_is_throttled_to_about_five_per_second(
    make_rig: RigFactory, clock: FakeClock
) -> None:
    payload = bytes(1024 * 200)  # 200 chunks, 50 ms apart = 10 s of "download"
    rig = await make_rig(FakeDownloader(payload, on_chunk=lambda: clock.advance(0.05)))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    progress = rig.log.of(JobProgress)
    assert 45 <= len(progress) <= 53  # ~5/s for 10 s, not 200
    assert progress[-1].size_done == len(payload)
    assert progress[-1].speed_bps == pytest.approx(1024 / 0.05, rel=0.05)  # 20 KiB/s


async def test_progress_without_time_passing_sends_first_and_last_only(
    make_rig: RigFactory,
) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    assert [p.size_done for p in rig.log.of(JobProgress)] == [1024, len(PAYLOAD)]


async def test_the_last_progress_goes_out_before_a_mid_way_stop(make_rig: RigFactory) -> None:
    """The throttle may swallow updates, but never the final one before a state change."""
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=5120, retryable=False))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.FAILED)
    mine = [e for e in rig.log.events if isinstance(e, (JobProgress, JobChanged))]
    last_progress = max(i for i, e in enumerate(mine) if isinstance(e, JobProgress))
    failed_at = next(
        i
        for i, e in enumerate(mine)
        if isinstance(e, JobChanged) and e.job.state is JobState.FAILED
    )
    assert last_progress < failed_at
    assert mine[last_progress].size_done == 5120  # type: ignore[union-attr]


SESSION = BrowserCookie("sid", "secret-session-cookie", "host")


async def test_browser_cookies_reach_every_run_and_are_saved_apart_from_the_job(
    make_rig: RigFactory,
) -> None:
    """Every attempt gets them, including a manual retry after a permanent failure (the user may
    have just signed in again). They're saved in the store's cookie table (D56), never in the
    job, which is copied, shown and announced."""
    rig = await make_rig(FakeDownloader(PAYLOAD, fail_at=2048, retryable=False))
    job = await rig.sched.add(rig.job(), cookies=[SESSION])
    assert rig.store.cookies == {job.id: (SESSION,)}
    await rig.until(job.id, JobState.FAILED)
    await rig.sched.resume(job.id)
    await rig.until(job.id, JobState.DONE)
    assert [t.cookies for t in rig.backend.tasks] == [(SESSION,), (SESSION,)]
    assert "secret-session-cookie" not in repr(rig.store.history)
    assert "secret-session-cookie" not in repr(rig.log.events)
    assert "secret-session-cookie" not in repr(rig.backend.tasks)  # repr hides the value


async def test_cookies_are_forgotten_once_done_or_removed(make_rig: RigFactory) -> None:
    rig = await make_rig()
    done = await rig.sched.add(rig.job(), cookies=[SESSION])
    gone = await rig.sched.add(rig.job(), paused=True, cookies=[SESSION])
    await rig.until(done.id, JobState.DONE)
    await rig.sched.remove(gone.id)
    assert rig.sched._cookies == {}  # pyright: ignore[reportPrivateUsage]
    assert rig.store.cookies == {}


async def test_a_logged_in_download_resumes_with_its_cookies_after_a_restart(
    make_rig: RigFactory,
) -> None:
    """The shipping line's "survives a reboot", for a download behind a login (D56). A cookie
    that expired while Moltrex was closed stays out: the browser wouldn't send it either."""
    store = MemoryJobStore()
    first = await make_rig(store=store)
    stale = BrowserCookie("old", "expired-value", "host", expires=1.0)
    job = await first.sched.add(first.job(), paused=True, cookies=[SESSION, stale])
    await first.sched.shutdown()

    second = await make_rig(store=store)
    await second.sched.resume(job.id)
    await second.until(job.id, JobState.DONE)
    assert [t.cookies for t in second.backend.tasks] == [(SESSION,)]
    assert store.cookies == {}


# --- a fresh link for an expired one (D73) --------------------------------------------------------

FRESH = BrowserCookie("sid", "todays-session", "host")


async def test_a_new_link_continues_the_same_file_where_it_stopped(make_rig: RigFactory) -> None:
    backend = FakeDownloader(
        PAYLOAD, fail_at=2048, retryable=False, fail_kind=ErrorKind.LINK_EXPIRED
    )
    rig = await make_rig(backend)
    old = rig.job(request=RequestInfo(page="https://host.example/get", referrer="https://host/"))
    job = await rig.sched.add(old, cookies=[SESSION])
    await rig.until(job.id, JobState.FAILED)

    request = RequestInfo(referrer="https://host.example/", user_agent="Firefox/161.0")
    queued = await rig.sched.new_link(
        job.id, "fake://host/signed-again", request=request, cookies=[FRESH], filename="other.bin"
    )
    assert (queued.state, queued.error) == (JobState.QUEUED, None)
    done = await rig.until(job.id, JobState.DONE)

    assert backend.bytes_served == len(PAYLOAD)  # nothing was downloaded twice
    last = backend.tasks[-1]
    assert (last.url, last.cookies) == ("fake://host/signed-again", (FRESH,))  # not the old ones
    assert last.request.user_agent == "Firefox/161.0"
    assert done.request.page == "https://host.example/get"  # kept when the new one didn't say
    assert done.filename == old.filename  # it already had a name
    assert done.target_dir is not None
    assert (Path(done.target_dir) / str(done.filename)).read_bytes() == PAYLOAD


async def test_only_a_stopped_download_takes_a_new_link(make_rig: RigFactory) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=asyncio.Event()))
    running = await rig.sched.add(rig.job())
    await rig.until(running.id, JobState.RUNNING)
    before = rig.sched.get(running.id).url
    with pytest.raises(InvalidActionError):
        await rig.sched.new_link(running.id, "fake://host/new", request=RequestInfo())
    assert rig.sched.get(running.id).url == before
    with pytest.raises(UnknownJobError):
        await rig.sched.new_link("gone", "fake://host/new", request=RequestInfo())


class _SlowFinish(FakeDownloader):
    """Every byte is in, then finishing (fsync + rename of a big file) takes a while."""

    def __init__(self) -> None:
        super().__init__(PAYLOAD)
        self.finishing = asyncio.Event()
        self.release = asyncio.Event()

    async def download(self, task: DownloadTask, events: DownloadEvents) -> DownloadResult:
        result = await super().download(task, events)
        self.finishing.set()
        await self.release.wait()
        return result


async def test_the_bar_hits_100_percent_when_the_last_byte_lands_not_after_finishing(
    make_rig: RigFactory,
) -> None:
    backend = _SlowFinish()
    rig = await make_rig(backend)  # the fake clock never moves: only the "finished" rule fires
    job = await rig.sched.add(rig.job())
    await backend.finishing.wait()
    assert rig.sched.get(job.id).state is JobState.RUNNING
    assert rig.log.of(JobProgress)[-1].size_done == len(PAYLOAD)
    backend.release.set()
    await rig.until(job.id, JobState.DONE)


async def test_recovered_jobs_waiting_their_turn_are_queued_on_disk_too(
    make_rig: RigFactory,
) -> None:
    """Memory and store agree after recovery (D21), even for a job that can't relaunch yet."""
    crashed = [
        Job.create(f"fake://x/{i}", now=1.0, backend="fake", filename=f"c{i}.bin").transition(
            JobState.RUNNING, now=2.0
        )
        for i in range(2)
    ]
    gate = asyncio.Event()  # hold the first one running
    rig = await make_rig(
        FakeDownloader(PAYLOAD, gate=gate), settings(max_simultaneous=1), MemoryJobStore(crashed)
    )
    await rig.backend.started.wait()
    await rig.worker.call(lambda: None)  # let queued writes land
    waiting = next(j for j in rig.sched.jobs() if j.state is JobState.QUEUED)
    assert rig.store.rows[waiting.id].state is JobState.QUEUED
    gate.set()


# --- auto-organise (D30) ------------------------------------------------------------------------


async def test_a_job_in_the_default_folder_is_handed_the_organise_rules(
    make_rig: RigFactory,
) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    done = await rig.until(job.id, JobState.DONE)
    task = rig.backend.tasks[0]
    assert task.dest_dir == rig.dl and task.organise == Settings().organise.rules()
    assert not done.organise and not rig.store.rows[job.id].organise  # sorted: its folder is final


async def test_the_organise_flag_is_written_with_the_pinned_folder(make_rig: RigFactory) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.RUNNING)
    stored = rig.store.rows[job.id]
    assert stored.target_dir == str(rig.dl) and stored.organise  # a crash now still sorts it
    gate.set()
    await rig.until(job.id, JobState.DONE)


async def test_a_folder_the_user_chose_is_never_reorganised(
    make_rig: RigFactory, tmp_path: Path
) -> None:
    rig = await make_rig()
    mine = tmp_path / "Projects"
    mine.mkdir()
    job = await rig.sched.add(rig.job(target_dir=str(mine)))
    await rig.until(job.id, JobState.DONE)
    assert rig.backend.tasks[0].organise is None and not rig.store.rows[job.id].organise


async def test_switching_organise_off_applies_to_downloads_already_queued(
    make_rig: RigFactory,
) -> None:
    gate = asyncio.Event()
    rig = await make_rig(FakeDownloader(PAYLOAD, gate=gate))
    job = await rig.sched.add(rig.job())
    await rig.log.wait_for(lambda: bool(rig.backend.tasks))  # the backend has it
    await rig.sched.pause(job.id)
    await rig.until(job.id, JobState.PAUSED)
    await rig.sched.apply_settings(settings(organise=False))
    gate.set()
    await rig.sched.resume(job.id)
    await rig.until(job.id, JobState.DONE)
    assert rig.backend.tasks[0].organise is not None and rig.backend.tasks[-1].organise is None


@pytest.mark.linux
async def test_a_download_folder_that_cant_be_created_says_why(
    make_rig: RigFactory, tmp_path: Path
) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    rig = await make_rig()
    try:
        job = await rig.sched.add(rig.job(target_dir=str(locked / "new")))
        failed = await rig.until(job.id, JobState.FAILED)
    finally:
        locked.chmod(0o700)
    assert failed.error is not None and failed.error.kind is ErrorKind.PERMISSION
    assert "can't create the download folder" in failed.error.detail


# --- site logins (D33) --------------------------------------------------------------------------

SITE = "https://files.example"
SECRET = "hunter2-but-longer"


async def test_a_site_that_wants_a_login_asks_the_user_then_finishes(
    make_rig: RigFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = await make_rig(FakeDownloader(PAYLOAD, needs_login=SiteLogin(SITE, "me", SECRET)))
    job = await rig.sched.add(rig.job())
    failed = await rig.until(job.id, JobState.FAILED)
    assert failed.error is not None and failed.error.kind is ErrorKind.NEEDS_PASSWORD
    await rig.log.wait_for(lambda: bool(rig.log.of(LoginNeeded)))
    asked = rig.log.of(LoginNeeded)[0]
    assert asked == LoginNeeded(job.id, SITE, "Members", rejected=False)
    # announced only after the FAILED state it explains is on disk and announced
    events = rig.log.events
    failed_at = next(
        i
        for i, e in enumerate(events)
        if isinstance(e, JobChanged) and e.job.state is JobState.FAILED
    )
    assert events.index(asked) > failed_at

    await rig.sched.log_in(job.id, "me", SECRET)
    done = await rig.until(job.id, JobState.DONE)
    assert rig.backend.tasks[-1].login == SiteLogin(SITE, "me", SECRET)
    assert done.error is None
    # golden rule 4: the password is in no log line, no event, no stored job
    assert SECRET not in caplog.text
    assert not any(SECRET in repr(e) for e in rig.log.events)
    assert not any(SECRET in repr(row) for row in rig.store.rows.values())
    assert SECRET not in repr(rig.backend.tasks[-1])


async def test_a_refused_login_asks_again_and_says_so(make_rig: RigFactory) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, needs_login=SiteLogin(SITE, "me", SECRET)))
    job = await rig.sched.add(rig.job())
    await rig.log.wait_for(lambda: len(rig.log.of(LoginNeeded)) == 1)
    await rig.sched.log_in(job.id, "me", "wrong")
    await rig.log.wait_for(lambda: len(rig.log.of(LoginNeeded)) == 2)
    assert rig.log.of(LoginNeeded)[1].rejected


async def test_logging_in_needs_a_site_that_asked(make_rig: RigFactory) -> None:
    rig = await make_rig()
    job = await rig.sched.add(rig.job())
    await rig.until(job.id, JobState.DONE)
    with pytest.raises(InvalidActionError, match="didn't ask"):
        await rig.sched.log_in(job.id, "me", SECRET)
    with pytest.raises(UnknownJobError):
        await rig.sched.log_in("nope", "me", SECRET)


async def test_logins_are_forgotten_when_the_job_ends(make_rig: RigFactory) -> None:
    rig = await make_rig(FakeDownloader(PAYLOAD, needs_login=SiteLogin(SITE, "me", SECRET)))
    finished = await rig.sched.add(rig.job())
    await rig.log.wait_for(lambda: len(rig.log.of(LoginNeeded)) == 1)
    await rig.sched.log_in(finished.id, "me", SECRET)
    await rig.until(finished.id, JobState.DONE)
    removed = await rig.sched.add(rig.job())
    await rig.log.wait_for(lambda: len(rig.log.of(LoginNeeded)) == 2)
    await rig.sched.log_in(removed.id, "me", "wrong")
    await rig.log.wait_for(lambda: len(rig.log.of(LoginNeeded)) == 3)
    await rig.sched.remove(removed.id)
    assert rig.sched._logins == {} and rig.sched._login_asked == {}  # pyright: ignore[reportPrivateUsage]
