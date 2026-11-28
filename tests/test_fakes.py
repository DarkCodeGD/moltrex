# SPDX-License-Identifier: GPL-3.0-or-later
"""The async test setup works, and FakeClock behaves like a Clock that never really waits."""

from __future__ import annotations

import asyncio
import time

from moltrex.core.clock import Clock, SystemClock
from tests.fakes import FakeClock


async def test_fake_clock_jumps_forward_instantly(clock: FakeClock) -> None:
    started = time.perf_counter()
    t0 = clock.monotonic()
    await clock.sleep(3600)
    assert clock.monotonic() == t0 + 3600
    assert clock.sleeps == [3600]
    assert time.perf_counter() - started < 1  # an "hour" took no real time


async def test_fake_clock_lets_other_tasks_run(clock: FakeClock) -> None:
    ran: list[str] = []

    async def other() -> None:
        ran.append("other")

    task = asyncio.create_task(other())
    await clock.sleep(1)  # yields once, like a real sleep would
    assert ran == ["other"]
    await task


async def test_system_clock_is_monotonic() -> None:
    clock: Clock = SystemClock()
    a = clock.monotonic()
    await clock.sleep(0)
    assert clock.monotonic() >= a


def test_fake_clock_satisfies_the_clock_protocol() -> None:
    clock: Clock = FakeClock()  # pyright checks this assignment structurally
    clock_any: object = clock
    assert hasattr(clock_any, "monotonic") and hasattr(clock_any, "sleep")
