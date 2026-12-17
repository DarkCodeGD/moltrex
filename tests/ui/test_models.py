# SPDX-License-Identifier: GPL-3.0-or-later
"""The download list model: a faithful mirror of the core's events (D40)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from moltrex.core.events import (
    JobAdded,
    JobChanged,
    JobProgress,
    JobRemoved,
    JobRetrying,
    LoginNeeded,
    QueueReordered,
)
from moltrex.core.failures import ErrorKind
from moltrex.core.job import Job, JobError, JobState
from moltrex.core.organise import DEFAULT_RULES, OrganiseRules
from moltrex.ui.models import ROLE_NAMES, JobFilter, JobListModel, Role, StateKey
from tests.ui.qt import args

MB = 1024**2


def make(url: str = "https://a.test/file.iso", **fields: object) -> Job:
    job = Job.create(url, now=1.0)
    return replace(job, **fields)  # type: ignore[arg-type]


def running(**fields: object) -> Job:
    return make(**{"state": JobState.RUNNING, "size_total": 100 * MB, **fields})


def value(model: JobListModel, row: int, role: Role) -> object:
    return model.data(model.index(row, 0), role)


def names(model: JobListModel | JobFilter) -> list[str]:
    return [str(model.data(model.index(i, 0), Role.NAME)) for i in range(model.rowCount())]


@pytest.fixture
def model(qtbot: QtBot) -> JobListModel:
    del qtbot  # a QApplication must exist
    return JobListModel()


def test_qml_sees_camel_case_role_names() -> None:
    by_name = {bytes(v.data()).decode() for v in ROLE_NAMES.values()}
    assert {"jobId", "name", "stateKey", "statusText", "fixLabel", "speedLimit"} <= by_name
    assert len(by_name) == len(Role)


def test_a_snapshot_loads_in_queue_order(model: JobListModel) -> None:
    b = make("https://a.test/b.zip", position=2)
    a = make("https://a.test/a.zip", position=1)
    model.load([b, a], seq=0)
    assert model.loaded
    assert names(model) == ["a.zip", "b.zip"]
    assert model.job(a.id) == a
    assert model.job("nope") is None


def test_events_before_the_snapshot_are_replayed_unless_it_has_them(
    model: JobListModel,
) -> None:
    old = make("https://a.test/old.bin")
    new = make("https://a.test/new.bin", position=1)
    model.apply(1, JobAdded(old))  # the snapshot (taken at 2) already has this one, and newer
    model.apply(3, JobAdded(new))  # this one came after
    assert model.rowCount() == 0  # nothing shows before the snapshot
    model.load([replace(old, state=JobState.DONE)], seq=2)
    assert names(model) == ["old.bin", "new.bin"]
    assert value(model, 0, Role.STATUS_TEXT) == "Finished"  # not dragged back to "Up next"


def test_early_progress_is_replayed_too(model: JobListModel) -> None:
    job = running()
    model.apply_progress([(5, JobProgress(job.id, 50 * MB, None, 2 * MB))])
    model.load([job], seq=4)
    assert value(model, 0, Role.DONE_TEXT) == "50.0 MB of 100 MB"
    assert value(model, 0, Role.SPEED_TEXT) == "2.00 MB/s"


def test_old_progress_never_undoes_a_newer_state(model: JobListModel) -> None:
    job = running()
    model.load([job], seq=0)
    paused = replace(job, state=JobState.PAUSED, size_done=60 * MB)
    model.apply(10, JobChanged(paused))
    model.apply_progress([(9, JobProgress(job.id, 55 * MB, None, 3 * MB))])  # older
    model.apply_progress([(11, JobProgress(job.id, 70 * MB, None, 3 * MB))])  # but stopped
    assert value(model, 0, Role.STATUS_TEXT) == "Paused"
    assert value(model, 0, Role.DONE_TEXT) == "60.0 MB of 100 MB"
    assert value(model, 0, Role.SPEED_TEXT) == ""


def test_progress_from_before_a_restart_is_ignored(model: JobListModel) -> None:
    """Restart keeps the job running but starts from zero; an 80 MB update that was already on
    its way must not show up afterwards."""
    job = running(size_done=40 * MB)
    model.load([job], seq=0)
    model.apply(10, JobChanged(replace(job, size_done=0)))  # the restart
    model.apply_progress([(9, JobProgress(job.id, 80 * MB, None, 3 * MB))])
    assert value(model, 0, Role.DONE_TEXT) == ""
    model.apply_progress([(11, JobProgress(job.id, 1 * MB, None, 3 * MB))])
    assert value(model, 0, Role.DONE_TEXT) == "1.00 MB of 100 MB"


def test_progress_updates_only_the_progress_roles(qtbot: QtBot, model: JobListModel) -> None:
    job = running()
    model.load([job], seq=0)
    with qtbot.waitSignal(model.dataChanged) as blocker:
        model.apply_progress([(1, JobProgress(job.id, 25 * MB, None, 4 * MB))])
    assert Role.NAME not in args(blocker)[2]
    assert Role.FRACTION in args(blocker)[2]
    assert value(model, 0, Role.FRACTION) == pytest.approx(0.25)
    assert value(model, 0, Role.PERCENT_TEXT) == "25%"
    assert value(model, 0, Role.ETA_TEXT) == "19 s"
    assert model.total_speed() == 4 * MB
    model.apply_progress([(2, JobProgress("gone", 1, None, 1.0))])  # unknown job: ignored


def test_a_stopped_download_forgets_its_speed(model: JobListModel) -> None:
    job = running()
    model.load([job], seq=0)
    model.apply_progress([(1, JobProgress(job.id, 1, None, 5 * MB))])
    model.apply(2, JobChanged(replace(job, state=JobState.PAUSED)))
    model.apply(3, JobChanged(job))  # resumed: no stale "5.00 MB/s" before the first update
    assert value(model, 0, Role.SPEED_TEXT) == ""
    assert model.total_speed() == 0


def test_a_retry_shows_and_clears(model: JobListModel) -> None:
    job = running()
    model.load([job], seq=0)
    model.apply(1, JobRetrying(job.id, JobError(ErrorKind.TIMEOUT), wait=5, attempt=1))
    assert value(model, 0, Role.STATUS_TEXT) == "Trying again soon"
    model.apply_progress([(2, JobProgress(job.id, 1, None, 9.0))])
    assert value(model, 0, Role.STATUS_TEXT) == "Downloading"


def test_rows_come_and_go(qtbot: QtBot, model: JobListModel) -> None:
    model.load([], seq=0)
    a, b = make("https://a.test/a", position=1), make("https://a.test/b", position=0)
    with qtbot.waitSignal(model.statesChanged):
        model.apply(1, JobAdded(a))
    model.apply(2, JobAdded(b))  # goes before a: lower position
    assert names(model) == ["b", "a"]
    model.apply(3, JobRemoved(b.id))
    model.apply(4, JobRemoved("never-there"))
    assert names(model) == ["a"]


def test_queue_order_follows_the_core(model: JobListModel) -> None:
    a, b, c = (make(f"https://a.test/{n}", position=i) for i, n in enumerate("abc"))
    model.load([a, b, c], seq=0)
    view = JobFilter(model)
    model.apply(1, QueueReordered((c.id, a.id, b.id)))
    assert names(view) == ["c", "a", "b"]
    assert model.queue_ids() == [c.id, a.id, b.id]
    assert model.job(c.id).position == 0  # type: ignore[union-attr]  # as the core saved it
    model.apply(2, JobChanged(replace(b, position=-1)))  # a move through JobChanged
    assert names(view)[0] == "b"


def test_a_new_order_keeps_every_view_and_its_delegates(qtbot: QtBot, model: JobListModel) -> None:
    """The views re-sort (`VerticalSortHint`): QML keeps its delegates for that. A reset, a
    row move or a hint-less layout change makes it rebuild them all (the inspector replayed
    its slide-in at each click on "Move up")."""
    del qtbot
    jobs = [make(f"https://a.test/{n}", position=i) for i, n in enumerate("abcde")]
    model.load(jobs, seq=0)
    view = JobFilter(model)
    hints: list[object] = []
    rebuilt: list[str] = []
    with_hint = ("QList<QPersistentModelIndex>", "QAbstractItemModel::LayoutChangeHint")
    # The overload that carries the hint (PySide's stubs don't know signals take an index).
    hinted = view.layoutChanged[with_hint]  # pyright: ignore[reportIndexIssue]
    hinted.connect(lambda _parents, hint: hints.append(hint))
    for signal in (view.modelReset, view.rowsMoved, model.rowsMoved, model.layoutChanged):
        signal.connect(lambda *_, name=signal: rebuilt.append(str(name)))
    a, b, c, d, e = (j.id for j in jobs)
    model.apply(1, QueueReordered((a, d, b, c, e)))
    assert names(view) == ["a", "d", "b", "c", "e"]
    model.apply(2, QueueReordered((e, d, c, b, a)))  # any order at all still comes out right
    assert names(view) == ["e", "d", "c", "b", "a"]
    model.apply(3, JobChanged(replace(jobs[4], position=9)))  # and a move by JobChanged
    assert names(view)[-1] == "e"
    assert rebuilt == []
    sort = JobFilter.LayoutChangeHint.VerticalSortHint
    assert hints and all(h == sort for h in hints)
    hints.clear()
    now = model.job(a)
    assert now is not None
    model.apply(4, JobChanged(replace(now, state=JobState.PAUSED)))
    assert hints == []  # a change that moves nothing re-sorts nothing


def place(model: JobListModel) -> dict[str, tuple[object, object]]:
    return {
        str(value(model, i, Role.NAME)): (
            value(model, i, Role.QUEUE_AHEAD),
            value(model, i, Role.QUEUE_BEHIND),
        )
        for i in range(model.rowCount())
    }


def test_each_waiting_download_knows_its_place_in_line(qtbot: QtBot, model: JobListModel) -> None:
    """Only waiting downloads are in line: running, paused and finished ones are not, and
    don't count, wherever they sit in the queue."""
    run = make("https://a.test/run", position=0, state=JobState.RUNNING)
    a = make("https://a.test/a", position=1)
    done = make("https://a.test/done", position=2, state=JobState.DONE)
    b = make("https://a.test/b", position=3)
    c = make("https://a.test/c", position=4)
    model.load([run, a, done, b, c], seq=0)
    assert place(model) == {
        "run": (-1, -1), "a": (0, 2), "done": (-1, -1), "b": (1, 1), "c": (2, 0)
    }  # fmt: skip
    with qtbot.waitSignal(model.dataChanged) as changed:
        model.apply(1, QueueReordered((run.id, c.id, a.id, done.id, b.id)))
    assert set(args(changed)[2]) == {Role.QUEUE_RANK, Role.QUEUE_AHEAD, Role.QUEUE_BEHIND}
    assert place(model)["c"] == (0, 2)
    model.apply(2, JobChanged(replace(a, state=JobState.PAUSED)))  # leaves the line
    assert place(model) == {
        "run": (-1, -1), "c": (0, 1), "a": (-1, -1), "done": (-1, -1), "b": (1, 0)
    }  # fmt: skip
    model.apply(3, JobAdded(make("https://a.test/new", position=9)))  # joins at the end
    assert place(model)["new"] == (2, 0) and place(model)["b"] == (1, 1)
    model.apply(4, JobRemoved(c.id))
    assert place(model)["b"] == (0, 1)
    assert model.waiting_ids() == [b.id, model.queue_ids()[-1]]


def test_progress_never_recounts_the_line(qtbot: QtBot, model: JobListModel) -> None:
    job = running()
    model.load([job, make(position=1)], seq=0)
    with qtbot.waitSignal(model.dataChanged) as changed:
        model.apply_progress([(1, JobProgress(job.id, 25 * MB, None, 4 * MB))])
    assert Role.QUEUE_AHEAD not in args(changed)[2] and Role.QUEUE_RANK not in args(changed)[2]


def test_events_the_model_doesnt_own_are_ignored(model: JobListModel) -> None:
    model.load([], seq=0)
    model.apply(1, LoginNeeded("x", "https://a.test", None, rejected=False))
    assert model.rowCount() == 0


@pytest.mark.parametrize(
    ("state", "key", "status"),
    [
        (JobState.RUNNING, "active", "Downloading"),
        (JobState.VERIFYING, "active", "Checking"),
        (JobState.QUEUED, "queued", "Up next"),
        (JobState.PAUSED, "paused", "Paused"),
        (JobState.DONE, "done", "Finished"),
    ],
)
def test_every_state_has_a_look_and_a_word(
    model: JobListModel, state: JobState, key: str, status: str
) -> None:
    model.load([make(state=state)], seq=0)
    assert value(model, 0, Role.STATE_KEY) == key
    assert value(model, 0, Role.STATUS_TEXT) == status


def test_a_failure_brings_its_explanation_and_its_button(model: JobListModel) -> None:
    failed = make(state=JobState.FAILED, error=JobError(ErrorKind.NEEDS_PASSWORD))
    other = make(state=JobState.FAILED, error=JobError(ErrorKind.DISK_FULL))
    model.load([failed, other], seq=0)
    assert value(model, 0, Role.STATUS_TEXT) == "Sign-in needed"
    assert value(model, 0, Role.FIX_KEY) == "enter_password"
    assert value(model, 0, Role.FIX_LABEL) == "Sign in…"
    assert value(model, 0, Role.ERROR_MESSAGE)
    assert value(model, 1, Role.STATUS_TEXT) == "Needs attention"
    assert value(model, 1, Role.ERROR_ACTION)


def test_a_finished_download_is_full_and_quiet(model: JobListModel) -> None:
    model.load([make(state=JobState.DONE, size_total=None, size_done=3 * MB)], seq=0)
    assert value(model, 0, Role.FRACTION) == 1.0
    assert value(model, 0, Role.PERCENT_TEXT) == "100%"
    assert value(model, 0, Role.ETA_TEXT) == ""


def test_unknown_sizes_and_fresh_jobs_show_nothing_made_up(model: JobListModel) -> None:
    model.load([make(), running(size_total=None)], seq=0)
    assert value(model, 0, Role.PERCENT_TEXT) == ""
    assert value(model, 0, Role.DONE_TEXT) == ""
    assert value(model, 1, Role.FRACTION) == -1.0  # QML draws an indeterminate bar
    assert value(model, 1, Role.ETA_TEXT) == ""


def test_every_role_answers(model: JobListModel) -> None:
    job = make(target_dir="/home/me/Downloads", speed_limit=512)
    model.load([job], seq=0)
    assert value(model, 0, Role.JOB_ID) == job.id
    assert value(model, 0, Role.HOST) == "a.test"
    assert value(model, 0, Role.URL) == job.url
    assert value(model, 0, Role.FOLDER) == str(Path("/home/me/Downloads"))  # outside home
    assert value(model, 0, Role.ADDED_AT) == 1.0
    assert value(model, 0, Role.SPEED_LIMIT) == 512
    assert value(model, 0, Role.BADGE) == "ISO"
    assert value(model, 0, Role.CATEGORY) == "disk_images"
    assert model.data(model.index(0, 0)) == "file.iso"  # DisplayRole is the name
    assert model.data(model.index(0, 0), 9999) is None
    assert model.data(model.index(5, 0), Role.NAME) is None


def test_counts_by_state(model: JobListModel) -> None:
    model.load([running(), running(), make(state=JobState.PAUSED)], seq=0)
    assert (model.count(StateKey.ACTIVE), model.count(StateKey.PAUSED)) == (2, 1)
    assert model.count(StateKey.FAILED) == 0


# --- the filters -------------------------------------------------------------------------------


@pytest.fixture
def mixed(model: JobListModel) -> JobListModel:
    model.load(
        [
            running(filename="Fedora-KDE.iso", position=0),
            make(filename="Report.pdf", state=JobState.DONE, position=1),
            make(filename="fedora-notes.txt", state=JobState.PAUSED, position=2),
        ],
        seq=0,
    )
    return model


def test_the_sidebar_filters_by_state(qtbot: QtBot, mixed: JobListModel) -> None:
    view = JobFilter(mixed)
    assert view.rowCount() == 3
    with qtbot.waitSignal(view.groupChanged):
        view.setProperty("group", "done")
    assert names(view) == ["Report.pdf"]
    with qtbot.assertNotEmitted(view.groupChanged):
        view.setProperty("group", "nonsense")  # ignored, not "show nothing"
        view.setProperty("group", "done")  # unchanged
    assert view.property("group") == "done"


def test_search_ignores_case_and_combines_with_the_group(mixed: JobListModel) -> None:
    view = JobFilter(mixed)
    view.setProperty("search", "  FEDORA ")
    assert view.property("search") == "FEDORA"
    assert names(view) == ["Fedora-KDE.iso", "fedora-notes.txt"]
    view.setProperty("group", "paused")
    assert names(view) == ["fedora-notes.txt"]


def test_search_finds_the_website_too(mixed: JobListModel) -> None:
    mixed.apply(1, JobAdded(make("https://download.kde.org/x", filename="plasma.tar.xz",
                                 position=3)))  # fmt: skip
    view = JobFilter(mixed)
    view.setProperty("search", "kde")
    assert names(view) == ["Fedora-KDE.iso", "plasma.tar.xz"]  # by name, by website


def test_the_sidebar_filters_by_category_combined_with_the_state(
    qtbot: QtBot, mixed: JobListModel
) -> None:
    view = JobFilter(mixed)
    with qtbot.waitSignal(view.categoryChanged):
        view.setProperty("category", "documents")
    assert names(view) == ["Report.pdf", "fedora-notes.txt"]
    view.setProperty("group", "paused")
    assert names(view) == ["fedora-notes.txt"]
    with qtbot.assertNotEmitted(view.categoryChanged):
        view.setProperty("category", "documents")
    view.setProperty("category", "")
    view.setProperty("group", "all")
    assert view.rowCount() == 3


def test_counts_by_category(mixed: JobListModel) -> None:
    assert mixed.category_counts() == {"disk_images": 1, "documents": 2}


def test_the_users_own_organise_lists_decide_the_category(
    qtbot: QtBot, mixed: JobListModel
) -> None:
    view = JobFilter(mixed)
    view.setProperty("category", "documents")
    mine = OrganiseRules.from_lists({"documents": "pdf", "programs": "txt"})
    with qtbot.waitSignal(mixed.statesChanged):
        mixed.set_rules(mine)
    assert mixed.category_counts() == {"other": 1, "documents": 1, "programs": 1}
    assert names(view) == ["Report.pdf"]  # the filter followed
    with qtbot.assertNotEmitted(mixed.statesChanged):
        mixed.set_rules(mine)  # unchanged: nothing to redo
    JobListModel().set_rules(DEFAULT_RULES)  # an empty list has nothing to repaint


def test_a_download_that_gets_its_name_may_change_category(
    qtbot: QtBot, model: JobListModel
) -> None:
    """A queued download is named from its link until the server says otherwise."""
    job = make("https://a.test/get?id=7")
    model.load([job], seq=0)
    assert model.category_counts() == {"other": 1}
    with qtbot.waitSignal(model.statesChanged):
        model.apply(1, JobChanged(replace(job, filename="clip.mp4")))
    assert model.category_counts() == {"videos": 1}


def test_a_state_change_moves_a_row_between_groups(mixed: JobListModel) -> None:
    view = JobFilter(mixed)
    view.setProperty("group", "active")
    first = mixed.job(str(mixed.data(mixed.index(0, 0), Role.JOB_ID)))
    assert first is not None
    mixed.apply(1, JobChanged(replace(first, state=JobState.PAUSED)))
    assert view.rowCount() == 0


def test_the_inspector_filter_shows_one_job(mixed: JobListModel) -> None:
    view = JobFilter(mixed)
    job_id = str(mixed.data(mixed.index(1, 0), Role.JOB_ID))
    view.setProperty("jobId", job_id)
    view.setProperty("group", "active")  # ignored while a job is picked
    assert names(view) == ["Report.pdf"]
    assert view.property("jobId") == job_id
    view.setProperty("jobId", "")
    assert view.rowCount() == 1  # back to the group


def test_the_inspector_filter_shows_nothing_until_a_job_is_picked(mixed: JobListModel) -> None:
    view = JobFilter(mixed, single=True)
    assert view.rowCount() == 0  # never "everything": that would stack every inspector
    job_id = str(mixed.data(mixed.index(2, 0), Role.JOB_ID))
    view.setProperty("jobId", job_id)
    assert names(view) == ["fedora-notes.txt"]
    view.setProperty("jobId", "")
    assert view.rowCount() == 0


@pytest.mark.parametrize(
    ("state", "pause", "resume", "cancel"),
    [
        (JobState.QUEUED, True, False, True),
        (JobState.RUNNING, True, False, True),
        (JobState.VERIFYING, False, False, True),
        (JobState.PAUSED, False, True, True),
        (JobState.FAILED, False, False, True),  # retried through its fix button
        (JobState.DONE, False, False, False),  # only "Remove from list"
    ],
)
def test_each_state_offers_only_what_the_core_allows(
    model: JobListModel, state: JobState, pause: bool, resume: bool, cancel: bool
) -> None:
    model.load([make(state=state)], seq=0)
    assert value(model, 0, Role.CAN_PAUSE) is pause
    assert value(model, 0, Role.CAN_RESUME) is resume
    assert value(model, 0, Role.CAN_CANCEL) is cancel


def test_a_finished_file_can_be_opened_and_shown(model: JobListModel) -> None:
    done = make(state=JobState.DONE, filename="My #1 file.iso", target_dir="/data/Get 100%")
    unfinished = make(filename="x.iso", target_dir="/data")
    model.load([done, unfinished], seq=0)
    assert value(model, 0, Role.FILE_URL) == "file:///data/Get%20100%25/My%20%231%20file.iso"
    assert value(model, 0, Role.FOLDER_URL) == "file:///data/Get%20100%25"
    assert value(model, 1, Role.FILE_URL) == ""
    assert value(model, 1, Role.FOLDER_URL) == ""


def test_the_folder_reads_from_home(model: JobListModel) -> None:
    model.load([make(target_dir=str(Path.home() / "Downloads")), make()], seq=0)
    assert value(model, 0, Role.FOLDER) == "~/Downloads"
    assert value(model, 1, Role.FOLDER) == ""  # not pinned yet: "your download folder"


@pytest.mark.parametrize(
    ("kind", "ready", "retry_too"),
    [
        (ErrorKind.TIMEOUT, True, False),  # Try again (the fix IS trying again)
        (ErrorKind.CHANGED, True, False),  # Start over
        (ErrorKind.NEEDS_SIGN_IN, True, True),  # Open in browser; the site may relent by itself
        (ErrorKind.DISK_FULL, True, True),  # Change folder…, or free up space and try again
        (ErrorKind.PERMISSION, True, True),
        (ErrorKind.PROXY, True, True),  # Proxy settings…, then try again
        (ErrorKind.INTERNAL, True, True),  # Copy a bug report, or just try again
        (ErrorKind.NEEDS_PASSWORD, True, False),  # Sign in…
    ],
)
def test_only_working_fix_buttons_are_offered(
    model: JobListModel, kind: ErrorKind, ready: bool, retry_too: bool
) -> None:
    model.load([make(state=JobState.FAILED, error=JobError(kind, "HTTP 999 Detail"))], seq=0)
    assert value(model, 0, Role.FIX_READY) is ready
    assert value(model, 0, Role.RETRY_TOO) is retry_too
    assert value(model, 0, Role.ERROR_DETAIL) == "HTTP 999 Detail"
    model.load([make()], seq=0)
    assert value(model, 0, Role.FIX_READY) is False
    assert value(model, 0, Role.RETRY_TOO) is False
    assert value(model, 0, Role.ERROR_DETAIL) == ""


def test_finishing_is_announced_once(qtbot: QtBot, model: JobListModel) -> None:
    job = running()
    already = make(state=JobState.DONE)
    model.load([job, already], seq=0)
    with qtbot.waitSignal(model.finished) as blocker:
        model.apply(1, JobChanged(replace(job, state=JobState.DONE)))
    assert args(blocker) == [job.id]
    with qtbot.assertNotEmitted(model.finished):
        model.apply(2, JobChanged(replace(job, state=JobState.DONE, filename="again")))
        model.apply(3, JobChanged(replace(already, filename="renamed")))
