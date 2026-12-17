# SPDX-License-Identifier: GPL-3.0-or-later
"""CoreAPI through CoreRunner, driven from ordinary threads, exactly as the Qt UI will drive it."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from moltrex.core.api import CoreAPI
from moltrex.core.errors import (
    InvalidActionError,
    TrashError,
    UnknownJobError,
    UnsupportedUrlError,
)
from moltrex.core.events import CoreEvent, JobChanged, JobProgress, SettingsChanged
from moltrex.core.job import BrowserCookie, Job, JobState
from moltrex.core.runner import CoreNotRunningError, CoreRunner
from moltrex.core.settings import InvalidSettingError, Settings
from moltrex.core.store import StoreTooNewError
from tests.fakes import FakeDownloader, MemoryJobStore, ThreadGate

PAYLOAD = bytes(range(256)) * 40
WAIT = 5.0


@dataclass
class Harness:
    """A running core plus thread-safe ways to wait for what it announces."""

    runner: CoreRunner
    store: MemoryJobStore
    saved: list[Settings]
    downloads: Path
    events: list[CoreEvent] = field(default_factory=list)
    threads: set[int] = field(default_factory=set)
    _cond: threading.Condition = field(default_factory=threading.Condition)

    def record(self, event: CoreEvent) -> None:
        with self._cond:
            self.events.append(event)
            self.threads.add(threading.get_ident())
            self._cond.notify_all()

    def wait_until(self, predicate: Callable[[], bool]) -> None:
        with self._cond:
            assert self._cond.wait_for(predicate, WAIT), "timed out waiting for the core"

    def wait_state(self, job_id: str, state: JobState) -> None:
        self.wait_until(
            lambda: any(
                isinstance(e, JobChanged) and e.job.id == job_id and e.job.state is state
                for e in self.events
            )
        )


def start_core(
    tmp_path: Path,
    *,
    backend: FakeDownloader | None = None,
    store: MemoryJobStore | None = None,
    settings: Settings | None = None,
    trash: Callable[[Path], None] | None = None,
) -> Harness:
    store = store if store is not None else MemoryJobStore()
    saved: list[Settings] = []
    downloads = tmp_path / "Downloads"
    runner = CoreRunner(
        lambda: CoreAPI.open(
            store=store,
            backends=[backend or FakeDownloader(PAYLOAD)],
            settings=settings or Settings(),
            save_settings=saved.append,
            system_downloads=downloads,
            trash=trash,
        )
    )
    runner.start()
    harness = Harness(runner, store, saved, downloads)
    runner.api.subscribe(harness.record)
    return harness


@pytest.fixture
def core(tmp_path: Path) -> Iterator[Harness]:
    harness = start_core(tmp_path)
    yield harness
    harness.runner.stop()


# --- the round trip -------------------------------------------------------------------------------


def test_add_from_another_thread_downloads_into_the_system_folder(core: Harness) -> None:
    job = core.runner.call(CoreAPI.add, "fake://host/a", filename="a.bin").result(WAIT)
    assert job.backend == "fake" and job.state is JobState.QUEUED
    core.wait_state(job.id, JobState.DONE)
    assert (core.downloads / "Other" / "a.bin").read_bytes() == PAYLOAD  # sorted (D30)
    assert core.runner.call(CoreAPI.get, job.id).result(WAIT).state is JobState.DONE
    assert core.threads != {threading.get_ident()}  # callbacks ran on the core thread


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("../../../etc/passwd", "_.._.._etc_passwd"),
        ("/dev/stdin", "_dev_stdin"),
        ("a\0b.iso", "a_b.iso"),
        ("x" * 1000 + ".iso", None),  # cut to what a disk takes
        ("invoice\u202efdp.exe", "invoicefdp.exe"),  # reads "invoiceexe.pdf" with it
        ("..", None),  # nothing left: the server names it
    ],
)
def test_a_name_from_a_website_is_never_a_path(core: Harness, given: str, kept: str | None) -> None:
    """Whatever the backend: cleaned as it comes in (golden rule 5)."""
    job = core.runner.call(CoreAPI.add, "fake://host/a", filename=given, paused=True).result(WAIT)
    if kept is not None:
        assert job.filename == kept
    elif given == "..":
        assert job.filename is None
    else:
        assert job.filename is not None
        assert len(job.filename.encode()) <= 255 and job.filename.endswith(".iso")


def test_browser_cookies_go_from_add_to_the_backend(tmp_path: Path) -> None:
    backend = FakeDownloader(PAYLOAD)
    harness = start_core(tmp_path, backend=backend)
    cookie = BrowserCookie("sid", "secret", "host")
    try:
        job = harness.runner.call(CoreAPI.add, "fake://host/c", cookies=[cookie]).result(WAIT)
        harness.wait_state(job.id, JobState.DONE)
    finally:
        harness.runner.stop()
    assert [t.cookies for t in backend.tasks] == [(cookie,)]


def test_the_settings_folder_wins_over_the_system_one(core: Harness, tmp_path: Path) -> None:
    mine = tmp_path / "My Downloads"
    core.runner.call(CoreAPI.update_settings, {"downloads": {"folder": str(mine)}}).result(WAIT)
    job = core.runner.call(CoreAPI.add, "fake://host/b", filename="b.bin").result(WAIT)
    core.wait_state(job.id, JobState.DONE)
    assert (mine / "Other" / "b.bin").exists() and not (core.downloads / "Other").exists()


def test_a_started_download_keeps_its_folder_when_the_setting_changes(tmp_path: Path) -> None:
    """Its .part lives in the folder it started in; resuming elsewhere would start over and
    strand a half-downloaded file."""
    gate = ThreadGate()
    h = start_core(tmp_path, backend=FakeDownloader(PAYLOAD, gate=gate))
    try:
        job = h.runner.call(CoreAPI.add, "fake://host/k", filename="k.bin").result(WAIT)
        h.wait_state(job.id, JobState.RUNNING)
        assert h.store.rows[job.id].target_dir == str(h.downloads)  # pinned, and persisted
        h.runner.call(CoreAPI.pause, job.id).result(WAIT)
        elsewhere = tmp_path / "Elsewhere"
        h.runner.call(CoreAPI.update_settings, {"downloads": {"folder": str(elsewhere)}}).result(
            WAIT
        )
        h.runner.call(CoreAPI.resume, job.id).result(WAIT)
        gate.set()
        h.wait_state(job.id, JobState.DONE)
    finally:
        gate.set()
        h.runner.stop()
    assert (h.downloads / "Other" / "k.bin").read_bytes() == PAYLOAD and not elsewhere.exists()


def test_a_per_job_folder_wins_over_both(core: Harness, tmp_path: Path) -> None:
    target = tmp_path / "isos"
    job = core.runner.call(
        CoreAPI.add, "fake://host/c", filename="c.iso", target_dir=str(target)
    ).result(WAIT)
    core.wait_state(job.id, JobState.DONE)
    assert (target / "c.iso").exists()


def test_a_category_is_its_folder_inside_the_download_folder(core: Harness, tmp_path: Path) -> None:
    """The Add dialog's "Save to: Videos": the user's choice, so a .zip stays in Videos."""
    mine = tmp_path / "Mine"
    core.runner.call(CoreAPI.update_settings, {"downloads": {"folder": str(mine)}}).result(WAIT)
    job = core.runner.call(
        CoreAPI.add, "fake://host/v", filename="v.zip", category="videos"
    ).result(WAIT)
    assert job.target_dir == str(mine / "Videos") and not job.organise  # pinned when added
    core.wait_state(job.id, JobState.DONE)
    assert (mine / "Videos" / "v.zip").exists()
    other = core.runner.call(CoreAPI.add, "fake://host/o", category="other").result(WAIT)
    assert other.target_dir == str(mine / "Other")


@pytest.mark.parametrize(
    ("category", "target_dir", "words"),
    [
        ("spaceships", None, "doesn't know that category"),
        ("videos", "/x", "a folder or a category"),
    ],
)
def test_a_bad_category_is_refused_in_plain_words(
    core: Harness, category: str, target_dir: str | None, words: str
) -> None:
    with pytest.raises(InvalidActionError, match=words):
        core.runner.call(
            CoreAPI.add, "fake://host/x", category=category, target_dir=target_dir
        ).result(WAIT)
    assert core.runner.call(CoreAPI.list_jobs).result(WAIT) == []


def test_errors_cross_the_thread_boundary_with_their_plain_message(core: Harness) -> None:
    with pytest.raises(UnsupportedUrlError, match="can't download this kind of link"):
        core.runner.call(CoreAPI.add, "gopher://old").result(WAIT)
    with pytest.raises(UnknownJobError, match="isn't in the list"):
        core.runner.call(CoreAPI.pause, "missing").result(WAIT)


def test_cancel_versus_remove(core: Harness) -> None:
    paused = core.runner.call(CoreAPI.add, "fake://h/p", filename="p.bin", paused=True)
    done = core.runner.call(CoreAPI.add, "fake://h/d", filename="d.bin")
    p, d = paused.result(WAIT), done.result(WAIT)
    core.wait_state(d.id, JobState.DONE)
    with pytest.raises(InvalidActionError, match="remove it from the list"):
        core.runner.call(CoreAPI.cancel, d.id).result(WAIT)
    core.runner.call(CoreAPI.cancel, p.id).result(WAIT)
    core.runner.call(CoreAPI.remove, d.id).result(WAIT)
    assert core.runner.call(CoreAPI.list_jobs).result(WAIT) == []
    assert (core.downloads / "Other" / "d.bin").exists()  # removing the entry keeps the file


class FakeTrash:
    """A Trash that really moves files (into `bin`), and refuses the names in `refuse`."""

    def __init__(self, bin_dir: Path, refuse: frozenset[str] = frozenset()) -> None:
        self.bin = bin_dir
        self.bin.mkdir(parents=True, exist_ok=True)
        self.refuse = refuse
        self.asked: list[str] = []

    def __call__(self, path: Path) -> None:
        self.asked.append(path.name)
        if path.name in self.refuse:
            raise OSError("no Trash on this drive")
        path.rename(self.bin / path.name)


def finish(h: Harness, *names: str) -> list[Job]:
    jobs = [h.runner.call(CoreAPI.add, f"fake://host/{n}", filename=n).result(WAIT) for n in names]
    for job in jobs:
        h.wait_state(job.id, JobState.DONE)
    return [h.runner.call(CoreAPI.get, j.id).result(WAIT) for j in jobs]


def file_of(job: Job) -> Path:
    assert job.target_dir is not None and job.filename is not None
    return Path(job.target_dir) / job.filename


def test_clear_history_takes_only_finished_entries_and_keeps_their_files(
    tmp_path: Path,
) -> None:
    h = start_core(tmp_path, trash=FakeTrash(tmp_path / "bin"))
    try:
        done = finish(h, "a.bin", "b.bin")
        waiting = h.runner.call(CoreAPI.add, "fake://host/w", paused=True).result(WAIT)
        assert h.runner.call(CoreAPI.clear_finished).result(WAIT) == 2
        assert [j.id for j in h.runner.call(CoreAPI.list_jobs).result(WAIT)] == [waiting.id]
        assert all(file_of(j).exists() for j in done)
        assert h.runner.call(CoreAPI.clear_finished).result(WAIT) == 0
    finally:
        h.runner.stop()


def test_clear_history_can_move_the_files_to_the_trash(tmp_path: Path) -> None:
    trash = FakeTrash(tmp_path / "bin", refuse=frozenset({"stuck.bin"}))
    h = start_core(tmp_path, trash=trash)
    try:
        a, gone, stuck, folder = finish(h, "a.bin", "gone.bin", "stuck.bin", "folder.bin")
        file_of(gone).unlink()  # the user deleted it already: fine, nothing to throw away
        file_of(folder).unlink()
        file_of(folder).mkdir()  # something else took its name: not ours to throw away
        with pytest.raises(TrashError, match="this file to the Trash, so it's still in"):
            h.runner.call(CoreAPI.clear_finished, trash_files=True).result(WAIT)
        assert [j.id for j in h.runner.call(CoreAPI.list_jobs).result(WAIT)] == [stuck.id]
        assert trash.asked == ["a.bin", "stuck.bin"]
        assert (trash.bin / "a.bin").exists() and not file_of(a).exists()
        assert file_of(stuck).exists() and file_of(folder).is_dir()
    finally:
        h.runner.stop()


def test_many_refusals_are_counted(tmp_path: Path) -> None:
    trash = FakeTrash(tmp_path / "bin", refuse=frozenset({"x.bin", "y.bin"}))
    h = start_core(tmp_path, trash=trash)
    try:
        finish(h, "x.bin", "y.bin")
        with pytest.raises(TrashError, match="couldn't move 2 files") as caught:
            h.runner.call(CoreAPI.clear_finished, trash_files=True).result(WAIT)
        assert caught.value.count == 2
    finally:
        h.runner.stop()


def test_removing_one_entry_can_trash_its_file(tmp_path: Path) -> None:
    trash = FakeTrash(tmp_path / "bin", refuse=frozenset({"stuck.bin"}))
    h = start_core(tmp_path, trash=trash)
    try:
        ok, stuck = finish(h, "ok.bin", "stuck.bin")
        h.runner.call(CoreAPI.remove, ok.id, trash_file=True).result(WAIT)
        assert (trash.bin / "ok.bin").exists() and not file_of(ok).exists()
        with pytest.raises(TrashError, match="still in the list"):
            h.runner.call(CoreAPI.remove, stuck.id, trash_file=True).result(WAIT)
        assert h.runner.call(CoreAPI.get, stuck.id).result(WAIT).state is JobState.DONE
        # an unfinished one has no file to trash: removing it cancels, as always
        waiting = h.runner.call(CoreAPI.add, "fake://host/w", paused=True).result(WAIT)
        h.runner.call(CoreAPI.remove, waiting.id, trash_file=True).result(WAIT)
        assert trash.asked == ["ok.bin", "stuck.bin"]
        assert [j.id for j in h.runner.call(CoreAPI.list_jobs).result(WAIT)] == [stuck.id]
    finally:
        h.runner.stop()


def test_an_unfinished_download_never_trashes_what_sits_at_its_name(tmp_path: Path) -> None:
    """Its final name may already hold someone else's file (the download hasn't claimed the
    name yet): removing the download cancels it and leaves that file alone."""
    trash = FakeTrash(tmp_path / "bin")
    h = start_core(tmp_path, trash=trash)
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "report.pdf").write_text("not Moltrex's", encoding="utf-8")
    try:
        job = h.runner.call(
            CoreAPI.add, "fake://host/r", filename="report.pdf", target_dir=str(folder),
            paused=True,
        ).result(WAIT)  # fmt: skip
        h.runner.call(CoreAPI.remove, job.id, trash_file=True).result(WAIT)
        assert trash.asked == []
        assert (folder / "report.pdf").read_text(encoding="utf-8") == "not Moltrex's"
    finally:
        h.runner.stop()


def test_a_finished_entry_without_a_file_name_is_simply_cleared(tmp_path: Path) -> None:
    """A queue from an older or damaged Moltrex can hold a finished job with no name."""
    nameless = replace(Job.create("fake://host/n", now=1.0), state=JobState.DONE)
    store = MemoryJobStore()
    store.add(nameless)
    trash = FakeTrash(tmp_path / "bin")
    h = start_core(tmp_path, store=store, trash=trash)
    try:
        assert h.runner.call(CoreAPI.clear_finished, trash_files=True).result(WAIT) == 1
        assert trash.asked == []
    finally:
        h.runner.stop()


def test_without_a_trash_nothing_is_thrown_away(core: Harness) -> None:
    (job,) = finish(core, "keep.bin")
    with pytest.raises(InvalidActionError, match="can't use the Trash"):
        core.runner.call(CoreAPI.clear_finished, trash_files=True).result(WAIT)
    with pytest.raises(InvalidActionError, match="can't use the Trash"):
        core.runner.call(CoreAPI.remove, job.id, trash_file=True).result(WAIT)
    assert file_of(job).exists()
    assert core.runner.call(CoreAPI.list_jobs).result(WAIT) == [job]


def test_pause_all_and_resume_all(tmp_path: Path) -> None:
    gate = ThreadGate()
    h = start_core(tmp_path, backend=FakeDownloader(PAYLOAD, gate=gate))
    try:
        jobs = [
            h.runner.call(CoreAPI.add, f"fake://h/{i}", filename=f"{i}.bin").result(WAIT)
            for i in range(5)
        ]
        h.wait_state(jobs[2].id, JobState.RUNNING)  # 3 run (the default limit), 2 wait
        paused = h.runner.call(CoreAPI.pause_all).result(WAIT)
        assert {j.state for j in paused} == {JobState.PAUSED} and len(paused) == 5
        resumed = h.runner.call(CoreAPI.resume_all).result(WAIT)
        assert [j.id for j in resumed] == [j.id for j in jobs]
        # with the gate still shut, exactly the first three in the list got the free slots
        states = [j.state for j in h.runner.call(CoreAPI.list_jobs).result(WAIT)]
        assert states == [JobState.RUNNING] * 3 + [JobState.QUEUED] * 2
        gate.set()
        for j in jobs:
            h.wait_state(j.id, JobState.DONE)
    finally:
        gate.set()
        h.runner.stop()


def test_reorder_and_move_go_through(core: Harness) -> None:
    ids = [
        core.runner.call(CoreAPI.add, f"fake://h/{i}", filename=f"{i}", paused=True).result(WAIT).id
        for i in range(3)
    ]
    core.runner.call(CoreAPI.move, [ids[2]], 0).result(WAIT)
    core.runner.call(CoreAPI.reorder, [ids[1], ids[2], ids[0]]).result(WAIT)
    assert [j.id for j in core.runner.call(CoreAPI.list_jobs).result(WAIT)] == [
        ids[1],
        ids[2],
        ids[0],
    ]


# --- settings -------------------------------------------------------------------------------------


def test_settings_are_validated_saved_applied_then_announced(core: Harness) -> None:
    new = core.runner.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 7}}).result(
        WAIT
    )
    assert new.downloads.max_simultaneous == 7
    assert core.saved == [new]  # persisted before the announcement
    core.wait_until(lambda: any(isinstance(e, SettingsChanged) for e in core.events))
    assert core.runner.call(CoreAPI.get_settings).result(WAIT) == new


def test_a_settings_change_takes_effect_on_the_running_engine(tmp_path: Path) -> None:
    gate = ThreadGate()
    one_at_a_time = Settings(downloads=replace(Settings().downloads, max_simultaneous=1))
    h = start_core(tmp_path, backend=FakeDownloader(PAYLOAD, gate=gate), settings=one_at_a_time)
    try:
        a, b = [h.runner.call(CoreAPI.add, f"fake://h/{n}", filename=n).result(WAIT) for n in "ab"]
        h.wait_state(a.id, JobState.RUNNING)
        h.runner.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 2}}).result(WAIT)
        h.wait_state(b.id, JobState.RUNNING)  # started by the new limit, no restart needed
    finally:
        gate.set()
        h.runner.stop()


def test_invalid_settings_change_nothing(core: Harness) -> None:
    with pytest.raises(InvalidSettingError) as info:
        core.runner.call(
            CoreAPI.update_settings,
            {"downloads": {"max_simultaneous": 0}, "connections": {"retries": -1}},
        ).result(WAIT)
    assert len(info.value.problems) == 2
    assert core.saved == [] and core.runner.call(CoreAPI.get_settings).result(WAIT) == Settings()


def test_unchanged_settings_arent_rewritten(core: Harness) -> None:
    core.runner.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 3}}).result(WAIT)
    assert core.saved == []


# --- the runner -----------------------------------------------------------------------------------


def test_many_threads_at_once(core: Harness) -> None:
    errors: list[BaseException] = []

    def client(n: int) -> None:
        try:
            for i in range(10):
                core.runner.call(CoreAPI.add, f"fake://h/{n}-{i}", filename=f"{n}-{i}").result(WAIT)
        except BaseException as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    threads = [threading.Thread(target=client, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    jobs: list[Job] = core.runner.call(CoreAPI.list_jobs).result(WAIT)
    assert len(jobs) == 80 and len({j.position for j in jobs}) == 80  # no position handed out twice
    for j in jobs:
        core.wait_state(j.id, JobState.DONE)


def test_stop_checkpoints_running_downloads_and_closes_the_store(tmp_path: Path) -> None:
    store = MemoryJobStore()
    h = start_core(tmp_path, store=store, backend=FakeDownloader(PAYLOAD, gate=ThreadGate()))
    job = h.runner.call(CoreAPI.add, "fake://h/x", filename="x.bin").result(WAIT)
    h.wait_until(lambda: any(isinstance(e, JobProgress) for e in h.events))  # bytes are in
    h.runner.stop()  # the download is mid-file, held at the gate
    assert store.closed and store.rows[job.id].state is JobState.QUEUED
    assert store.rows[job.id].backend_state is not None
    with pytest.raises(CoreNotRunningError):
        h.runner.call(CoreAPI.list_jobs)
    h.runner.stop()  # twice is harmless


def test_startup_errors_surface_in_the_callers_thread() -> None:
    async def broken() -> CoreAPI:
        raise StoreTooNewError("queue.db was created by a newer Moltrex")

    runner = CoreRunner(broken)
    with pytest.raises(StoreTooNewError, match="newer Moltrex"):
        runner.start()
    assert not runner.running
    with pytest.raises(CoreNotRunningError):
        runner.call(CoreAPI.list_jobs)


def test_calling_through_the_door_from_the_core_thread_is_refused(core: Harness) -> None:
    outcome: list[BaseException] = []

    def on_event(event: CoreEvent) -> None:
        try:
            core.runner.call(CoreAPI.list_jobs)
        except RuntimeError as exc:
            outcome.append(exc)

    core.runner.api.subscribe(on_event)
    core.runner.call(CoreAPI.add, "fake://h/z", filename="z", paused=True).result(WAIT)
    core.wait_until(lambda: bool(outcome))
    assert "await the CoreAPI method directly" in str(outcome[0])
