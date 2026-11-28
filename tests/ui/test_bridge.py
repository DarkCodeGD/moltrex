# SPDX-License-Identifier: GPL-3.0-or-later
"""The core-to-Qt bridge: numbered, ordered, and progress batched (D40, golden rule 2)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

import pytest
from pytestqt.qtbot import QtBot

from moltrex.core.events import CoreEvent, JobProgress, JobRemoved, Subscriber
from moltrex.ui.bridge import EventBridge
from tests.ui.qt import args


class FakeBus:
    """Stands in for `CoreAPI.subscribe`, and emits from a thread of its own like the core."""

    def __init__(self) -> None:
        self.subscribers: list[Subscriber] = []

    def subscribe(self, callback: Subscriber) -> Callable[[], None]:
        self.subscribers.append(callback)
        return lambda: self.subscribers.remove(callback)

    def emit_from_thread(self, *events: CoreEvent) -> None:
        def send() -> None:
            for event in events:
                for callback in list(self.subscribers):
                    callback(event)

        thread = threading.Thread(target=send)
        thread.start()
        thread.join()


def progress(job_id: str, done: int) -> JobProgress:
    return JobProgress(job_id, done, 100, 10.0)


@pytest.fixture
def bus() -> FakeBus:
    return FakeBus()


@pytest.fixture
def bridge(qtbot: QtBot, bus: FakeBus) -> Iterator[EventBridge]:
    del qtbot  # only here to make sure a QApplication exists
    made = EventBridge(bus.subscribe, interval_ms=60_000)  # tests flush by hand
    yield made
    made.close()


def test_state_events_reach_the_qt_thread_in_order_and_numbered(
    qtbot: QtBot, bus: FakeBus, bridge: EventBridge
) -> None:
    seen: list[tuple[int, CoreEvent, bool]] = []
    bridge.arrived.connect(
        lambda seq, event: seen.append(
            (seq, event, threading.current_thread() is threading.main_thread())
        )
    )
    bus.emit_from_thread(JobRemoved("a"), progress("b", 1), JobRemoved("c"))
    qtbot.waitUntil(lambda: len(seen) == 2)
    assert seen == [(1, JobRemoved("a"), True), (3, JobRemoved("c"), True)]
    assert bridge.last_seq == 3


def test_progress_is_batched_keeping_only_the_latest_per_job(
    qtbot: QtBot, bus: FakeBus, bridge: EventBridge
) -> None:
    bus.emit_from_thread(progress("a", 1), progress("b", 5), progress("a", 2), progress("a", 3))
    with qtbot.waitSignal(bridge.progress) as blocker:
        bridge.flush()
    assert sorted(args(blocker)[0]) == [(2, progress("b", 5)), (4, progress("a", 3))]
    with qtbot.assertNotEmitted(bridge.progress):
        bridge.flush()  # nothing new: no empty batch, no pointless repaint


def test_the_timer_delivers_batches_by_itself(qtbot: QtBot, bus: FakeBus) -> None:
    bridge = EventBridge(bus.subscribe, interval_ms=20)
    try:
        with qtbot.waitSignal(bridge.progress, timeout=5000) as blocker:
            bus.emit_from_thread(progress("a", 7))
        assert args(blocker)[0] == [(1, progress("a", 7))]
    finally:
        bridge.close()


def test_closing_stops_listening(bus: FakeBus, bridge: EventBridge) -> None:
    assert len(bus.subscribers) == 1
    bridge.close()
    assert bus.subscribers == []
    bridge.close()  # twice is fine
