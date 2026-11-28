# SPDX-License-Identifier: GPL-3.0-or-later
"""The download list model: a faithful mirror of the core's events (D40)."""

from __future__ import annotations

from dataclasses import replace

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
    model.apply(1, QueueReordered((c.id, a.id, b.id)))
    assert names(model) == ["c", "a", "b"]
    model.apply(2, JobChanged(replace(b, position=-1)))  # a move through JobChanged
    assert names(model)[0] == "b"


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
    assert value(model, 0, Role.FOLDER) == "/home/me/Downloads"
    assert value(model, 0, Role.ADDED_AT) == 1.0
    assert value(model, 0, Role.SPEED_LIMIT) == 512
    assert value(model, 0, Role.BADGE) == "ISO"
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
