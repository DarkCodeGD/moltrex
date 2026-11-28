# SPDX-License-Identifier: GPL-3.0-or-later
"""Segment planning: exact tiling, no double work, never backwards, always finishes."""

from __future__ import annotations

import random

import pytest

from moltrex.backends.http.segments import ALIGN, Segment, SegmentPlan

MiB = 1024 * 1024


def check_invariants(plan: SegmentPlan) -> None:
    cursor = 0
    for seg in plan.segments:
        assert seg.start == cursor, "gap or overlap between segments"
        assert seg.end is not None and seg.start <= seg.pos <= seg.claimed <= seg.end
        cursor = seg.end
    assert cursor == plan.size


def test_a_fresh_plan_is_one_segment() -> None:
    plan = SegmentPlan.fresh(10 * MiB, min_split=MiB)
    seg = plan.claim()
    assert seg == Segment(0, 10 * MiB, 0, 0, active=True)
    assert plan.claim() is not None  # a second connection splits it


def test_splits_take_the_second_half_of_the_biggest_unfetched_stretch() -> None:
    plan = SegmentPlan.fresh(100 * MiB, min_split=MiB)
    first = plan.claim()
    assert first is not None
    first.claimed = first.pos = 10 * MiB  # the first connection got 10 MiB in
    second = plan.claim()
    assert second is not None
    assert second.start == 55 * MiB and first.end == 55 * MiB  # half of the 90 MiB still ahead
    assert second.start % ALIGN == 0
    check_invariants(plan)


def test_small_stretches_are_not_split() -> None:
    plan = SegmentPlan.fresh(3 * MiB, min_split=2 * MiB)
    assert plan.claim() is not None
    assert plan.claim() is None  # 3 MiB < 2 x min_split: not worth another connection


def test_leftover_segments_from_a_checkpoint_are_claimed_first() -> None:
    plan = SegmentPlan.restore(
        [(0, 4 * MiB, 4 * MiB), (4 * MiB, 8 * MiB, 5 * MiB), (8 * MiB, 9 * MiB, 8 * MiB)],
        size=9 * MiB,
        min_split=MiB,
    )
    assert plan.done == 4 * MiB + MiB
    a, b = plan.claim(), plan.claim()
    assert a is not None and b is not None and (a.start, b.start) == (4 * MiB, 8 * MiB)
    assert a.claimed == 5 * MiB  # refetch starts at the last SAFE byte


@pytest.mark.parametrize(
    "ranges",
    [
        [(0, 5, 0)],  # doesn't reach the size
        [(0, 5, 0), (6, 10, 6)],  # gap
        [(0, 6, 0), (5, 10, 5)],  # overlap
        [(0, 10, 11)],  # pos past the end
    ],
)
def test_a_damaged_checkpoint_is_rejected(ranges: list[tuple[int, int, int]]) -> None:
    with pytest.raises(ValueError, match="checkpoint segments"):
        SegmentPlan.restore(ranges, size=10, min_split=1)


def test_snapshot_merges_finished_neighbours() -> None:
    plan = SegmentPlan.restore(
        [(0, 10, 10), (10, 20, 20), (20, 30, 25), (30, 40, 40)], size=40, min_split=1
    )
    assert plan.snapshot() == [(0, 20, 20), (20, 30, 25), (30, 40, 40)]


@pytest.mark.parametrize("seed", range(300))
def test_random_schedules_keep_every_invariant_and_finish(seed: int) -> None:
    """Up to 8 'connections' fetch, write, finish, fail and get cancelled in random orders."""
    rng = random.Random(seed)
    size = rng.randint(1, 64) * MiB + rng.randint(0, MiB)
    plan = SegmentPlan.fresh(size, min_split=rng.choice([1, 100, 5000, 64 * 1024, MiB, 4 * MiB]))
    active: list[Segment] = []
    last_done = 0
    for _step in range(100_000):
        if plan.complete:
            break
        roll = rng.random()
        if (roll < 0.15 or not active) and len(active) < 8:
            seg = plan.claim()
            if seg is not None:
                active.append(seg)
        elif active:
            seg = rng.choice(active)
            assert seg.end is not None
            if roll < 0.9:  # fetch some bytes, then write some of what's buffered
                seg.claimed = min(seg.end, seg.claimed + rng.randint(1, 3 * MiB))
                seg.pos = rng.randint(seg.pos, seg.claimed)
            else:  # the connection drops or is cancelled: unwritten bytes are lost
                plan.release(seg)
            if seg.complete or not seg.active:
                plan.release(seg)
                active.remove(seg)
        check_invariants(plan)
        assert plan.done >= last_done, "progress went backwards"
        last_done = plan.done
    assert plan.complete, f"seed {seed}: never finished ({plan.done}/{size})"
    assert plan.done == size
