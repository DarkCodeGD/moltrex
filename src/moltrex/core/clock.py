# SPDX-License-Identifier: GPL-3.0-or-later
"""Time as an injectable dependency.

The scheduler, the speed limiter and crash-safety checkpoints all care about time. If they
called `time.monotonic()` and `asyncio.sleep()` directly, testing "checkpoint every 3 seconds"
would mean actually waiting. Instead they take a `Clock`, and tests pass a fake one that jumps
forward instantly (see `tests/fakes.py`).
"""

from __future__ import annotations

import asyncio
import time
from typing import Protocol


class Clock(Protocol):
    """A source of monotonic time plus an awaitable sleep."""

    def monotonic(self) -> float:
        """Seconds from an arbitrary fixed point; never goes backwards."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Suspend the calling task for `seconds`."""
        ...


class SystemClock:
    """The real clock, used everywhere outside tests."""

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
