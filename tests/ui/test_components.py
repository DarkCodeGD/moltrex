# SPDX-License-Identifier: GPL-3.0-or-later
"""Our QML components, loaded in a real engine and drawn offscreen (D41)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor
from PySide6.QtQuick import QQuickItem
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


# --- icons and buttons -------------------------------------------------------------------

BUTTONS = """
import QtQuick
import Moltrex
Window {
    width: 600; height: 60; visible: true
    Row {
        x: 10; y: 10; spacing: 12
        Button { objectName: "primary"; variant: "primary"; iconName: "add"; text: "Add link" }
        Button { objectName: "normal"; iconName: "resume"; text: "Resume all" }
        Button { objectName: "small"; small: true; iconName: "pause"; text: "Pause all" }
        Button { objectName: "off"; variant: "primary"; enabled: false; text: "Add download" }
    }
    Icon { objectName: "icon"; size: 16 }
}
"""


@pytest.fixture
def buttons(qtbot: QtBot) -> Iterator[Qml]:
    del qtbot
    made = Qml(BUTTONS)
    yield made
    made.close()


def scene_centre_y(item: QQuickItem) -> float:
    return item.mapToScene(QPointF(0, item.height() / 2)).y()


def test_every_icon_fills_its_whole_box(buttons: Qml) -> None:
    """The owner saw icons sitting low beside their text (2026-12-03): a Shape sizes itself
    to its drawing's bottom-right corner, so a "+" got a 13 px box instead of 16, and
    centring that box put the drawing ~1 px low and right. The box must be the full grid."""
    icon = buttons.find("icon")
    names = buttons.singleton("Moltrex", "Icons").property("paths").toVariant()
    assert names
    for name in names:
        icon.setProperty("name", name)
        assert (icon.property("width"), icon.property("height")) == (16, 16), name


@pytest.mark.parametrize("name", ["primary", "normal", "small"])
def test_a_buttons_icon_sits_on_its_middle(buttons: Qml, name: str) -> None:
    """Where the icon is *drawn* (the middle of its 24 px grid), not where its box is, lines
    up with the button's middle and the text's. Qt snaps a centred item to whole pixels, so
    an odd leftover can move either by half a pixel, never more."""
    button = buttons.find(name)
    assert isinstance(button, QQuickItem)
    row = button.property("contentItem").childItems()[0]
    icon, text = row.childItems()
    drawn = icon.mapToScene(QPointF(0, icon.property("size") / 2)).y()
    assert drawn == pytest.approx(scene_centre_y(button), abs=0.5)
    assert drawn == pytest.approx(scene_centre_y(text), abs=0.5)


def test_a_disabled_primary_button_fades_like_the_others(buttons: Qml) -> None:
    """The owner saw "Add download" (nothing pasted yet) as dark text on grey inside an
    orange border (2026-12-03): unreadable, and still saying "press me"."""
    off = buttons.find("off")
    colours = buttons.theme.property("color")
    assert off.property("fg") == QColor(colours["text"])
    assert off.property("edge") == QColor(colours["border"])
