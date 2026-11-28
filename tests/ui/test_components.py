# SPDX-License-Identifier: GPL-3.0-or-later
"""Our QML components, loaded in a real engine and drawn offscreen (D41)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from tests.ui.qt import Qml

SCENE = """
import QtQuick
import Moltrex
Window {
    width: 320; height: 60; visible: true
    MoltenBar { objectName: "bar"; x: 10; y: 10; width: 300 }
}
"""


@pytest.fixture
def scene(qtbot: QtBot) -> Iterator[Qml]:
    del qtbot
    made = Qml(SCENE)
    yield made
    made.close()


def look(scene: Qml) -> dict[str, bool]:
    return {
        name: bool(scene.find(name).property("visible")) for name in ("lava", "solidFill", "head")
    }


def test_it_loads_without_a_single_warning(scene: Qml) -> None:
    assert scene.errors == []


@pytest.mark.parametrize(
    ("kind", "value", "lava", "solid", "head"),
    [
        ("active", 0.5, True, False, True),
        ("active", -1.0, True, False, False),  # size unknown: a sliding segment, no head
        ("active", 0.0, False, False, False),  # nothing yet: just the track
        ("paused", 0.5, False, True, False),
        ("queued", 0.0, False, False, False),  # empty track
        ("queued", 0.3, False, True, False),  # partly there: honest cooled rock
        ("done", 1.0, False, True, False),
        ("failed", 0.4, False, True, False),
    ],
)
def test_every_state_has_its_look(
    qtbot: QtBot, scene: Qml, kind: str, value: float, lava: bool, solid: bool, head: bool
) -> None:
    bar = scene.find("bar")
    bar.setProperty("kind", kind)
    bar.setProperty("value", value)
    qtbot.waitUntil(lambda: look(scene) == {"lava": lava, "solidFill": solid, "head": head})


def test_the_fill_glides_instead_of_jumping(qtbot: QtBot, scene: Qml) -> None:
    bar = scene.find("bar")
    bar.setProperty("kind", "active")
    bar.setProperty("value", 0.8)
    assert bar.property("shown") < 0.8  # still on its way
    qtbot.waitUntil(lambda: bar.property("shown") == pytest.approx(0.8))


def test_without_motion_the_fill_jumps_straight_there(qtbot: QtBot) -> None:
    del qtbot
    still = Qml(SCENE, motion_scale=0)
    try:
        bar = still.find("bar")
        bar.setProperty("value", 0.8)
        assert bar.property("shown") == pytest.approx(0.8)
    finally:
        still.close()


def test_finishing_while_watched_pulses_once(qtbot: QtBot, scene: Qml) -> None:
    bar = scene.find("bar")
    bar.setProperty("kind", "active")
    with qtbot.waitSignal(bar.finished):  # type: ignore[attr-defined]
        bar.setProperty("kind", "done")
    qtbot.waitUntil(lambda: scene.find("pulse").property("opacity") > 0.1)
    qtbot.waitUntil(lambda: scene.find("pulse").property("opacity") == 0, timeout=5000)
    with qtbot.assertNotEmitted(bar.finished, wait=50):  # type: ignore[attr-defined]
        bar.setProperty("kind", "done")  # already done: no second pulse


def test_a_download_loaded_as_finished_doesnt_pulse(qtbot: QtBot) -> None:
    del qtbot
    done = Qml(SCENE.replace('objectName: "bar";', 'objectName: "bar"; kind: "done"; value: 1;'))
    try:
        assert done.find("pulse").property("opacity") == 0
    finally:
        done.close()


def test_the_shared_clock_ticks_only_when_it_should(qtbot: QtBot, scene: Qml) -> None:
    clock = scene.singleton("Moltrex", "Clock")
    assert clock.property("ticking") is True
    phase = clock.property("phase")
    qtbot.waitUntil(lambda: clock.property("phase") != phase)  # it really moves
    clock.setProperty("active", False)  # window hidden, or nothing downloading
    assert clock.property("ticking") is False
    clock.setProperty("active", True)
    scene.theme.set_motion_scale(0)  # the desktop asked for no animation
    assert clock.property("ticking") is False
