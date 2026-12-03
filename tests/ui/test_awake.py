# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeping the computer awake only while downloads run, and only if allowed (D50)."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from moltrex.ui.awake import KeepAwake
from moltrex.ui.awake import reason as awake_reason

LINGER_MS = 80


class Recorder:
    """A stand-in inhibitor: what was asked, from the worker thread."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.threads: set[str] = set()
        self._lock = threading.Lock()

    def hold(self, reason: str) -> bool:
        assert reason == awake_reason() == "Downloading files"
        self._note("hold")
        return True

    def release(self) -> None:
        self._note("release")

    def _note(self, call: str) -> None:
        with self._lock:
            self.calls.append(call)
            self.threads.add(threading.current_thread().name)


class World:
    def __init__(self) -> None:
        self.running = 0
        self.allowed = True
        self.inhibitor = Recorder()
        self.awake = KeepAwake(
            lambda: self.running, lambda: self.allowed, self.inhibitor, linger_ms=LINGER_MS
        )

    def set(self, *, running: int | None = None, allowed: bool | None = None) -> None:
        if running is not None:
            self.running = running
        if allowed is not None:
            self.allowed = allowed
        self.awake.update()


@pytest.fixture
def world(qtbot: QtBot) -> Iterator[World]:
    del qtbot
    made = World()
    yield made
    made.awake.close()


def test_a_running_download_holds_it_at_once_off_the_gui_thread(qtbot: QtBot, world: World) -> None:
    assert world.inhibitor.calls == []
    world.set(running=1)
    qtbot.waitUntil(lambda: world.inhibitor.calls == ["hold"])
    world.set(running=3)  # more downloads: still the one request
    qtbot.wait(20)
    assert world.inhibitor.calls == ["hold"]
    assert world.inhibitor.threads == {"moltrex-awake_0"}


def test_it_lingers_before_letting_go(qtbot: QtBot, world: World) -> None:
    world.set(running=1)
    world.set(running=0)
    qtbot.wait(LINGER_MS // 3)
    assert world.inhibitor.calls == ["hold"]  # not yet
    qtbot.waitUntil(lambda: world.inhibitor.calls == ["hold", "release"])
    assert not world.awake.holding


def test_the_next_queued_download_in_time_keeps_it_held(qtbot: QtBot, world: World) -> None:
    world.set(running=1)
    world.set(running=0)
    qtbot.wait(LINGER_MS // 3)
    world.set(running=1)  # the next one in the queue started
    qtbot.wait(LINGER_MS * 2)
    assert world.inhibitor.calls == ["hold"]
    assert world.awake.holding


def test_switching_it_off_lets_go_at_once(qtbot: QtBot, world: World) -> None:
    world.set(running=2)
    world.set(allowed=False)
    qtbot.waitUntil(lambda: world.inhibitor.calls == ["hold", "release"], timeout=LINGER_MS // 2)
    world.set(running=3)
    qtbot.wait(20)
    assert world.inhibitor.calls == ["hold", "release"]  # off means off
    world.set(allowed=True)
    qtbot.waitUntil(lambda: world.inhibitor.calls == ["hold", "release", "hold"])


def test_quitting_lets_go_and_waits_for_it(world: World) -> None:
    world.set(running=1)
    world.awake.close()
    assert world.inhibitor.calls == ["hold", "release"]  # done, not just queued
    world.set(running=2)  # a late count change after quitting: ignored
    assert world.inhibitor.calls == ["hold", "release"]
