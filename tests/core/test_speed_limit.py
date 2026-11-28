# SPDX-License-Identifier: GPL-3.0-or-later
"""The total speed limit (D34): a shared token bucket that may go into debt."""

from __future__ import annotations

import asyncio

from moltrex.core.limits import SpeedLimiter
from tests.fakes import FakeClock

KiB = 1024


async def test_unlimited_never_waits() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock)
    for _ in range(1000):
        await limiter.take(64 * KiB)
    assert clock.sleeps == []


async def test_one_connection_is_held_to_the_limit() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 100 * KiB)
    start = clock.now
    for _ in range(100):  # 6400 KiB at 100 KiB/s: 64 s, minus the 0.25 s burst
        await limiter.take(64 * KiB)
    assert abs((clock.now - start) - (64 - 0.25)) < 0.01


async def test_many_connections_share_one_limit() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 256 * KiB)
    start = clock.now

    async def connection() -> None:
        for _ in range(40):
            await limiter.take(16 * KiB)

    await asyncio.gather(*(connection() for _ in range(8)))  # 8 x 640 KiB = 5120 KiB
    elapsed = clock.now - start
    assert 5120 / 256 - 0.5 < elapsed < 5120 / 256 + 0.5  # 20 s at the shared limit


async def test_an_idle_download_may_only_burst_a_little() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 100 * KiB)
    clock.advance(3600)  # an hour of not downloading doesn't bank an hour of allowance
    start = clock.now
    await limiter.take(25 * KiB)  # the burst covers 0.25 s worth: no wait
    assert clock.now == start
    await limiter.take(100 * KiB)
    assert abs((clock.now - start) - 1.0) < 0.01


async def test_raising_the_limit_frees_waiting_connections_at_once() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 1 * KiB)
    waiting = asyncio.create_task(limiter.take(600 * KiB))  # 10 minutes of debt at 1 KiB/s
    for _ in range(5):
        await asyncio.sleep(0)
    limiter.set_rate(0)
    await waiting
    assert len(clock.sleeps) <= 6  # stopped within a slice or two, not 6000 slices later


async def test_sleeps_are_sliced_so_changes_are_felt_quickly() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 10 * KiB)
    await limiter.take(30 * KiB)
    assert clock.sleeps and max(clock.sleeps) <= SpeedLimiter.SLICE


async def test_setting_the_same_limit_changes_nothing() -> None:
    clock = FakeClock()
    limiter = SpeedLimiter(clock, 100 * KiB)
    await limiter.take(125 * KiB)  # into debt
    debt_paid_at = clock.now
    limiter.set_rate(100 * KiB)  # e.g. an unrelated setting changed: no free reset
    await limiter.take(25 * KiB)
    assert clock.now > debt_paid_at
