# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's animation speed, read the way KDE and GNOME store it."""

from __future__ import annotations

import pytest

from moltrex.platform import motion
from moltrex.platform.paths import config_dir

pytestmark = pytest.mark.linux


@pytest.mark.parametrize(
    ("text", "scale"),
    [
        ("[KDE]\nAnimationDurationFactor=0.5\n", 0.5),
        ("[KDE]\nAnimationDurationFactor=0\n", 0.0),  # Plasma's "Instant"
        ("[KDE]\nAnimationDurationFactor=2\n", 2.0),
        ("[KDE]\nAnimationDurationFactor=50\n", motion.MAX_SCALE),
        ("[KDE]\nAnimationDurationFactor=-1\n", 1.0),
        ("[KDE]\nAnimationDurationFactor=nan\n", 1.0),
        ("[KDE]\nAnimationDurationFactor=fast\n", 1.0),
        ("[KDE]\nanimationdurationfactor=0.5\n", 1.0),  # KDE's keys are case-sensitive
        ("[General]\nAnimationDurationFactor=0.5\n", 1.0),  # wrong group
        ("[KDE]\nSingleClick=false\n", 1.0),
        ("", 1.0),
        ("not an ini file at all", 1.0),
        ("[KDE]\nAnimationDurationFactor=0.5\n[KDE]\nAnimationDurationFactor=0.25\n", 0.25),
        ("[KDE]\nWidgetStyle=%u\nAnimationDurationFactor=0.5\n", 0.5),  # no % interpolation
        ("[KDE][$i]\nAnimationDurationFactor=0.5\n", 0.5),  # locked by the admin: still applies
        ("[KDE][Sub]\nAnimationDurationFactor=0.5\n", 1.0),  # a subgroup is another group
        ("[KDE]\nAnimationDurationFactor = 0.5 \n", 0.5),
        ("[KDE]\ngarbage line\nAnimationDurationFactor=0.5\n", 0.5),  # skipped, like KConfig
    ],
)
def test_kdeglobals_is_read_like_plasma_writes_it(text: str, scale: float) -> None:
    assert motion.parse_kde(text) == scale


def test_on_kde_the_users_kdeglobals_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    kdeglobals = config_dir().parent / "kdeglobals"
    assert motion.animation_scale() == 1.0  # no file yet: Plasma's defaults
    kdeglobals.parent.mkdir(parents=True, exist_ok=True)
    kdeglobals.write_text("[KDE]\nAnimationDurationFactor=0.5\n", encoding="utf-8")
    assert motion.animation_scale() == 0.5
    kdeglobals.write_bytes(b"[KDE]\nAnimationDurationFactor=0\n\xff\xfe")  # stray bytes
    assert motion.animation_scale() == 0.0


@pytest.mark.parametrize(
    ("desktop", "answer", "scale"),
    [
        ("GNOME", "false\n", 0.0),
        ("ubuntu:GNOME", "false\n", 0.0),
        ("GNOME", "true\n", 1.0),
        ("GNOME", None, 1.0),  # gsettings missing or failing
        ("X-Cinnamon", "false\n", 0.0),
        ("XFCE", "false\n", 1.0),  # not asked: XFCE doesn't use that switch
        ("", "false\n", 1.0),
    ],
)
def test_gnome_style_desktops_use_the_reduce_animations_switch(
    monkeypatch: pytest.MonkeyPatch, desktop: str, answer: str | None, scale: float
) -> None:
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    assert motion.animation_scale(gnome_query=lambda: answer) == scale


def test_asking_gsettings_never_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")  # no gsettings to find
    assert motion._ask_gsettings() is None  # pyright: ignore[reportPrivateUsage]
