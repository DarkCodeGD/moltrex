# SPDX-License-Identifier: GPL-3.0-or-later
"""The scheduler's helpers: per-host connection cap, event bus, and the store thread."""

from __future__ import annotations

import asyncio
import logging
import threading

import pytest

from moltrex.core.events import CoreEvent, EventBus, JobRemoved
from moltrex.core.job import Job
from moltrex.core.limits import HostLimiter
from moltrex.core.store import StoreWorker
from tests.fakes import MemoryJobStore

# --- HostLimiter ---------------------------------------------------------------------------------


async def _hold(limiter: HostLimiter, host: str, release: asyncio.Event, inside: list[int]) -> None:
    async with limiter.connection(host):
        inside.append(1)
        await release.wait()


async def test_connections_per_host_are_capped_and_hosts_are_independent() -> None:
    limiter = HostLimiter(2)
    release, inside = asyncio.Event(), []
    tasks = [
        asyncio.create_task(_hold(limiter, "CDN.example.com", release, inside)) for _ in range(5)
    ]
    other = asyncio.create_task(_hold(limiter, "mirror.org", release, inside))
    for _ in range(5):
        await asyncio.sleep(0)
    assert limiter.open_connections("cdn.example.com") == 2  # host names are case-insensitive
    assert limiter.open_connections("mirror.org") == 1
    release.set()
    await asyncio.gather(*tasks, other)
    assert len(inside) == 6 and limiter.open_connections("cdn.example.com") == 0


async def test_raising_the_cap_admits_waiters_immediately() -> None:
    limiter = HostLimiter(1)
    release, inside = asyncio.Event(), []
    tasks = [asyncio.create_task(_hold(limiter, "h", release, inside)) for _ in range(3)]
    for _ in range(3):
        await asyncio.sleep(0)
    assert len(inside) == 1
    await limiter.set_limit(3)
    for _ in range(3):
        await asyncio.sleep(0)
    assert len(inside) == 3
    release.set()
    await asyncio.gather(*tasks)


async def test_a_cancelled_waiter_doesnt_leak_a_slot() -> None:
    limiter = HostLimiter(1)
    release, inside = asyncio.Event(), []
    holder = asyncio.create_task(_hold(limiter, "h", release, inside))
    waiter = asyncio.create_task(_hold(limiter, "h", release, inside))
    await asyncio.sleep(0)
    waiter.cancel()
    release.set()
    await holder
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert limiter.open_connections("h") == 0


async def test_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        HostLimiter(0)
    with pytest.raises(ValueError, match="at least 1"):
        await HostLimiter(1).set_limit(0)


# --- EventBus ------------------------------------------------------------------------------------


def test_a_failing_subscriber_doesnt_stop_delivery(caplog: pytest.LogCaptureFixture) -> None:
    bus, got = EventBus(), []

    def bad(event: CoreEvent) -> None:
        raise RuntimeError("subscriber bug")

    bus.subscribe(bad)
    bus.subscribe(got.append)
    with caplog.at_level(logging.ERROR):
        bus.emit(JobRemoved("x"))
    assert got == [JobRemoved("x")] and "subscriber" in caplog.text


def test_unsubscribe_and_unsubscribing_during_delivery() -> None:
    bus, got = EventBus(), []

    def once(event: CoreEvent) -> None:
        got.append(event)
        unsubscribe()  # removing yourself mid-delivery is fine

    unsubscribe = bus.subscribe(once)
    bus.emit(JobRemoved("a"))
    bus.emit(JobRemoved("b"))
    assert got == [JobRemoved("a")]
    unsubscribe()  # twice is harmless


# --- StoreWorker ---------------------------------------------------------------------------------


async def test_store_calls_run_off_the_loop_thread_in_order() -> None:
    store = MemoryJobStore()
    worker = StoreWorker(store)
    loop_thread = threading.get_ident()
    seen: list[tuple[int, int]] = []

    def record(n: int) -> int:
        seen.append((n, threading.get_ident()))
        return n

    results = await asyncio.gather(*(worker.call(record, n) for n in range(20)))
    assert results == list(range(20))
    assert [n for n, _ in seen] == list(range(20))  # FIFO
    assert {t for _, t in seen} != {loop_thread} and len({t for _, t in seen}) == 1
    worker.close()
    assert store.closed


async def test_a_write_happens_even_if_its_caller_is_cancelled() -> None:
    store = MemoryJobStore()
    worker = StoreWorker(store)
    gate = threading.Event()
    worker.submit(gate.wait)  # keep the store thread busy so the next write is queued, not running
    job = Job.create("fake://x", now=1.0)

    async def caller() -> None:
        await worker.call(store.add, job)

    task = asyncio.create_task(caller())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.set()
    worker.close()  # drains the queue
    assert store.rows == {job.id: job}


def test_background_write_failures_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    store = MemoryJobStore()
    worker = StoreWorker(store)
    with caplog.at_level(logging.ERROR):
        worker.submit(store.update, Job.create("fake://missing", now=1.0))
        worker.close()
    assert "background queue write failed" in caplog.text


async def test_moving_a_slot_between_hosts_cant_deadlock() -> None:
    """Two connections redirect in opposite directions with both caps full. Release-then-
    acquire means both get through; hold-and-wait would hang here forever."""
    limiter = HostLimiter(1)

    async def redirect(src: str, dst: str, both_hold: asyncio.Barrier) -> None:
        await limiter.acquire(src)
        await both_hold.wait()  # now both hosts are full
        await limiter.release(src)
        await limiter.acquire(dst)
        await limiter.release(dst)

    barrier = asyncio.Barrier(2)
    async with asyncio.timeout(2):
        await asyncio.gather(redirect("a", "b", barrier), redirect("b", "a", barrier))
    assert limiter.open_connections("a") == limiter.open_connections("b") == 0
