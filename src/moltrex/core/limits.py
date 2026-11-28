# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-website connection cap, shared by every download (settings: connections.per_host).

Eight downloads from one server with eight connections each would be 64 connections to the same
host. That gets you rate-limited or banned, and it's rude. Every backend connection takes a slot
here first:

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
