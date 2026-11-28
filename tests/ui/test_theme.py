# SPDX-License-Identifier: GPL-3.0-or-later
"""The look as data (D41): both palettes complete, readable, and following the desktop."""

from __future__ import annotations

import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from pytestqt.qtbot import QtBot

from moltrex.ui.theme import DARK, FAST, FLOW, LIGHT, MED, SLOW, Theme

#: Every text colour and what it's drawn on (docs/DESIGN.md: "Text pairs meet WCAG AA").
TEXT_PAIRS = [
    ("text", "bg"),
    ("text", "surface"),
    ("text", "surface2"),
    ("text", "raised"),
    ("text", "sel"),
    ("text2", "bg"),
    ("text2", "surface"),
    ("text2", "surface2"),
    ("text2", "sel"),
    ("accentText", "surface"),
    ("accentText", "sel"),
    ("onAccent", "accent"),
    ("gold", "surface"),
    ("crimson", "surface"),
    ("crimson", "wine"),
    ("text", "wine"),
]
AA = 4.5


def luminance(hex_colour: str) -> float:
    def channel(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_both_themes_define_every_token() -> None:
    assert DARK.keys() == LIGHT.keys()
    for colour in [*DARK.values(), *LIGHT.values()]:
        assert re.fullmatch(r"#[0-9A-F]{6}", colour), colour


@pytest.mark.parametrize("palette", [DARK, LIGHT], ids=["dark", "light"])
@pytest.mark.parametrize(("fg", "bg"), TEXT_PAIRS)
def test_text_is_readable_on_what_its_drawn_on(palette: dict[str, str], fg: str, bg: str) -> None:
    ratio = contrast(palette[fg], palette[bg])
    assert ratio >= AA, f"{fg} on {bg}: {ratio:.2f}:1"


def test_the_light_theme_stays_neutral() -> None:
    """Only the ember is warm: the greys have no colour cast (a warm grey read as brown)."""
    for token in ("bg", "surface", "surface2", "border", "text", "text2", "track", "cooled"):
        r, g, b = (int(LIGHT[token][i : i + 2], 16) for i in (1, 3, 5))
        assert max(r, g, b) - min(r, g, b) <= 12, token  # at most a faint cool tint
        assert b >= r, f"{token} leans warm"


# The offscreen platform has no desktop to ask (always "Unknown") and ignores requests, so these
# tests play the desktop: they call the slot Qt's `colorSchemeChanged` is connected to.


@pytest.fixture
def theme(qtbot: QtBot) -> Theme:
    del qtbot
    assert QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Unknown
    return Theme()


def test_dark_is_the_default_when_the_desktop_doesnt_say(theme: Theme) -> None:
    assert theme.property("dark") is True
    assert theme.property("color")["bg"] == DARK["bg"]


def test_it_follows_the_desktop_live(qtbot: QtBot, theme: Theme) -> None:
    with qtbot.waitSignal(theme.changed):
        theme.on_system_scheme(Qt.ColorScheme.Light)
    assert theme.property("dark") is False
    assert theme.property("color")["bg"] == LIGHT["bg"]
    with qtbot.assertNotEmitted(theme.changed):
        theme.on_system_scheme(Qt.ColorScheme.Light)  # no change, no repaint
    theme.on_system_scheme(Qt.ColorScheme.Dark)
    assert theme.property("dark") is True


def test_a_chosen_mode_wins_over_the_desktop(qtbot: QtBot, theme: Theme) -> None:
    theme.on_system_scheme(Qt.ColorScheme.Light)
    with qtbot.waitSignal(theme.changed):
        theme.setProperty("mode", "dark")
    assert theme.property("dark") is True
    with qtbot.assertNotEmitted(theme.changed):
        theme.on_system_scheme(Qt.ColorScheme.Dark)  # remembered, but the user chose
        theme.setProperty("mode", "purple")  # not a mode
        theme.setProperty("mode", "dark")  # unchanged
    theme.setProperty("mode", "light")
    assert theme.property("dark") is False
    theme.setProperty("mode", "system")  # back to the desktop, which is dark by now
    assert (theme.property("mode"), theme.property("dark")) == ("system", True)


def test_motion_follows_the_desktops_speed(qtbot: QtBot, theme: Theme) -> None:
    durations = ("fast", "med", "slow", "flow")
    assert [theme.property(d) for d in durations] == [FAST, MED, SLOW, FLOW]
    assert theme.property("animate") is True
    with qtbot.waitSignal(theme.motionChanged):
        theme.set_motion_scale(0.5)  # KDE's slider one notch faster
    assert [theme.property(d) for d in durations] == [60, 110, 160, 1500]
    theme.set_motion_scale(0)  # "Instant" / reduce animations
    assert [theme.property(d) for d in durations] == [0, 0, 0, 0]
    assert theme.property("animate") is False
    theme.set_motion_scale(-3)
    assert theme.property("motionScale") == 0.0
    with qtbot.assertNotEmitted(theme.motionChanged):
        theme.set_motion_scale(0)
