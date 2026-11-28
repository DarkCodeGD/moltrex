# SPDX-License-Identifier: GPL-3.0-or-later
"""The Job state machine: legal moves work, everything else is rejected, snapshots never change."""

from __future__ import annotations

import dataclasses
import itertools

import pytest

from moltrex.core.failures import ErrorKind
from moltrex.core.job import (
    TRANSITIONS,
    IllegalTransitionError,
    Job,
    JobError,
    JobState,
)

NOW = 1_700_000_000.0
ERR = JobError(ErrorKind.NETWORK, "ECONNRESET")


def job(state: JobState = JobState.QUEUED) -> Job:
    return dataclasses.replace(Job.create("https://example.com/f.iso", now=NOW), state=state)


def test_new_job_is_queued_with_a_unique_id() -> None:
    a, b = Job.create("https://x/a", now=NOW), Job.create("https://x/a", now=NOW)
    assert a.state is JobState.QUEUED
    assert a.id != b.id and len(a.id) == 32
    assert a.created_at == a.updated_at == NOW


def test_every_state_has_a_transition_entry() -> None:
    assert set(TRANSITIONS) == set(JobState)


ALL_PAIRS = list(itertools.product(JobState, JobState))


@pytest.mark.parametrize(("src", "dst"), ALL_PAIRS, ids=[f"{s}->{d}" for s, d in ALL_PAIRS])
def test_transition_table_is_enforced_for_every_pair(src: JobState, dst: JobState) -> None:
    j = job(src)
    error = ERR if dst is JobState.FAILED else None
    if dst in TRANSITIONS[src]:
        moved = j.transition(dst, now=NOW + 1, error=error)
        assert moved.state is dst and moved.updated_at == NOW + 1
    else:
        with pytest.raises(IllegalTransitionError):
            j.transition(dst, now=NOW + 1, error=error)


@pytest.mark.parametrize(
    "path",
    [
        # the happy path, with and without verification
        [JobState.RUNNING, JobState.VERIFYING, JobState.DONE],
        [JobState.RUNNING, JobState.DONE],
        # pause and resume goes back through the queue
        [JobState.RUNNING, JobState.PAUSED, JobState.QUEUED, JobState.RUNNING, JobState.DONE],
        # pausing before it ever started
        [JobState.PAUSED, JobState.QUEUED],
        # app quit mid-download, restarted later
        [JobState.RUNNING, JobState.QUEUED, JobState.RUNNING],
        # retry after failure, re-download after done
        [
            JobState.RUNNING,
            JobState.FAILED,
            JobState.QUEUED,
            JobState.RUNNING,
            JobState.DONE,
            JobState.QUEUED,
        ],
        # checksum mismatch during verification
        [JobState.RUNNING, JobState.VERIFYING, JobState.FAILED],
    ],
)
def test_real_world_paths_are_allowed(path: list[JobState]) -> None:
    j = job()
    for step in path:
        j = j.transition(step, now=NOW, error=ERR if step is JobState.FAILED else None)
    assert j.state is path[-1]


def test_failed_requires_an_error_and_other_states_clear_it() -> None:
    running = job(JobState.RUNNING)
    with pytest.raises(ValueError, match="error must be given"):
        running.transition(JobState.FAILED, now=NOW)
    with pytest.raises(ValueError, match="error must be given"):
        running.transition(JobState.DONE, now=NOW, error=ERR)
    failed = running.transition(JobState.FAILED, now=NOW, error=ERR)
    assert failed.error == ERR
    assert failed.transition(JobState.QUEUED, now=NOW).error is None


def test_snapshots_are_immutable_and_transitions_return_copies() -> None:
    original = job()
    moved = original.transition(JobState.RUNNING, now=NOW + 5)
    assert original.state is JobState.QUEUED  # untouched
    assert moved is not original and moved.id == original.id
    with pytest.raises(dataclasses.FrozenInstanceError):
        original.state = JobState.DONE  # type: ignore[misc]


def test_progress_and_fraction() -> None:
    j = job(JobState.RUNNING).with_progress(250, 1000, now=NOW)
    assert (j.size_done, j.size_total, j.fraction_done) == (250, 1000, 0.25)
    j = j.with_progress(500, None, now=NOW)  # None keeps the known total
    assert (j.size_total, j.fraction_done) == (1000, 0.5)
    assert job().fraction_done is None  # unknown size
    assert job().with_progress(10, 5, now=NOW).fraction_done == 1.0  # lying server: capped
    with pytest.raises(ValueError):
        j.with_progress(-1, None, now=NOW)


def test_active_states() -> None:
    assert job(JobState.RUNNING).is_active and job(JobState.VERIFYING).is_active
    assert not any(job(s).is_active for s in (JobState.QUEUED, JobState.PAUSED, JobState.DONE))


def test_state_values_are_stable_strings() -> None:
    # The store saves these strings. Renaming one is a schema change that needs a migration.
    assert [s.value for s in JobState] == [
        "queued",
        "running",
        "paused",
        "verifying",
        "failed",
        "done",
    ]
