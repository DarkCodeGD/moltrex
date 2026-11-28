# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared limits: the per-website connection cap and the total speed limit.

**HostLimiter** caps connections per website (settings: connections.per_host). Eight downloads from
one server with eight connections each would be 64 connections to the same host. That gets you
rate-limited or banned, and it's rude. Every backend connection takes a slot here first:

    async with limiter.connection("cdn.example.com"):
        ... open the connection and read ...

It's one counter per host plus a Condition, rather than one Semaphore per host, so the limit can
change live: raising it wakes the waiters at once, and lowering it lets current connections
finish while new ones wait. `acquire`/`release` exist for a connection that has to MOVE its slot
(a redirect to another website): release the old one first, then wait for the new one. Holding
one slot while waiting for another is how two downloads redirecting in opposite directions
would deadlock.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from moltrex.core.clock import Clock


class HostLimiter:
    def __init__(self, per_host: int) -> None:
        if per_host < 1:
            raise ValueError("per_host must be at least 1")
        self._limit = per_host
        self._open: dict[str, int] = {}
        self._changed = asyncio.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    def open_connections(self, host: str) -> int:
        return self._open.get(host.lower(), 0)

    async def set_limit(self, per_host: int) -> None:
        if per_host < 1:
            raise ValueError("per_host must be at least 1")
        async with self._changed:
            self._limit = per_host
            self._changed.notify_all()

    async def acquire(self, host: str) -> None:
        """Wait for a free slot on `host` and take it. Pair with `release()`."""
        key = host.lower()
        async with self._changed:
            await self._changed.wait_for(lambda: self._open.get(key, 0) < self._limit)
            self._open[key] = self._open.get(key, 0) + 1

    async def release(self, host: str) -> None:
        key = host.lower()
        async with self._changed:
            self._open[key] -= 1
            if not self._open[key]:
                del self._open[key]
            self._changed.notify_all()

    @asynccontextmanager
    async def connection(self, host: str) -> AsyncGenerator[None]:
        await self.acquire(host)
        try:
            yield
        finally:
            await self.release(host)


class SpeedLimiter:
    """The total download speed limit (settings: speed.limit_kib_per_s), one bucket for every
    connection of every download sharing it.

    A token bucket that may go into debt: a connection takes the bytes it just received, and
    if that leaves the bucket negative, it sleeps until its share of the debt is paid back.
    Eight connections then add up to exactly the limit, without a lock or a central queue,
    and the waiting connection stops reading, so TCP slows the sender down. Taking *after*
    reading is what makes it a real network limit, not just a slow writer.

    Sleeps run in short slices, so changing the limit is felt within `SLICE` seconds instead
    of after a long sleep queued under the old limit; a change also forgives the old debt.
    """

    BURST_SECONDS = 0.25  # how much unused allowance an idle download may spend at once
    SLICE = 0.1

    def __init__(self, clock: Clock, bytes_per_second: int = 0) -> None:
        self._clock = clock
        self._rate = 0
        self._tokens = 0.0
        self._stamp = clock.monotonic()
        self._generation = 0  # bumped by every change of the limit
        self.set_rate(bytes_per_second)

    @property
    def rate(self) -> int:
        """Bytes per second; 0 means unlimited."""
        return self._rate

    def set_rate(self, bytes_per_second: int) -> None:
        rate = max(0, bytes_per_second)
        if rate == self._rate:
            return
        self._rate = rate
        self._tokens = rate * self.BURST_SECONDS  # a fresh start under the new limit
        self._stamp = self._clock.monotonic()
        self._generation += 1  # sleepers notice and stop waiting out the old limit's debt

    async def take(self, size: int) -> None:
        """Account for `size` bytes just received, waiting if they went over the limit."""
        if self._rate == 0 or size <= 0:
            return
        now = self._clock.monotonic()
        burst = self._rate * self.BURST_SECONDS
        self._tokens = min(burst, self._tokens + (now - self._stamp) * self._rate) - size
        self._stamp = now
        if self._tokens >= 0:
            return
        wait, generation = -self._tokens / self._rate, self._generation
        while wait > 0 and generation == self._generation:
            step = min(wait, self.SLICE)
            await self._clock.sleep(step)
            wait -= step
