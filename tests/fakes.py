# SPDX-License-Identifier: GPL-3.0-or-later
"""Test doubles shared across the suite."""

from __future__ import annotations

import asyncio


class FakeClock:
    """A `moltrex.core.clock.Clock` where sleeping advances time instantly.

    `await clock.sleep(3)` moves `monotonic()` forward by 3 and yields to the event loop once,
    so code like "checkpoint every 3 s" can be tested in microseconds, deterministically.
    """

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)

    def advance(self, seconds: float) -> None:
        """Move time forward without sleeping (simulates time passing elsewhere)."""
        self.now += seconds
