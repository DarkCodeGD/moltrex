# SPDX-License-Identifier: GPL-3.0-or-later
"""How fast the desktop wants things to move (docs/DESIGN.md, "Less motion"; golden rule 8).

The answer is one number that every animation duration is multiplied by:

    1.0  normal          0.5  twice as fast          0.0  no animation at all

* **KDE Plasma** stores its "Animation speed" slider as `AnimationDurationFactor` in the
  `[KDE]` group of `kdeglobals` (missing = 1.0, the slider's far right "Instant" = 0).
* **GNOME** (and desktops built on its settings) has an on/off switch, "Reduce animations"
  shown as `org.gnome.desktop.interface enable-animations`; off = 0.0.
* Anywhere else, or when the setting can't be read: 1.0.

Read once at startup: both desktops apply a change to new windows, and so do we.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

NORMAL = 1.0
MAX_SCALE = 4.0  # KDE's slider ends well below this; a hand-edited 50 would freeze the UI
GSETTINGS_TIMEOUT = 2.0

#: Runs `gsettings get org.gnome.desktop.interface enable-animations` and returns its output,
#: or None if it couldn't. Swappable for tests.
GnomeQuery = Callable[[], str | None]


def animation_scale(*, gnome_query: GnomeQuery | None = None) -> float:
    """The desktop's animation speed factor (see the module docstring)."""
    if not sys.platform.startswith("linux"):
        return NORMAL
    desktops = {d.strip().upper() for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")}
    if "KDE" in desktops:
        return _kde_scale(_config_home() / "kdeglobals")
    if desktops & {"GNOME", "UNITY", "BUDGIE", "PANTHEON", "CINNAMON", "X-CINNAMON"}:
        return _gnome_scale((gnome_query or _ask_gsettings)())
    return NORMAL


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _kde_scale(path: Path) -> float:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return NORMAL  # no kdeglobals yet: Plasma's defaults
    return parse_kde(text)


def parse_kde(text: str) -> float:
    """`AnimationDurationFactor` from kdeglobals' text; NORMAL if absent or nonsense.

    Read line by line the way KConfig does, not with configparser: KDE files aren't strict INI
    (`[$i]` lock markers, `key[$e]` expansions), and KConfig skips a line it can't read instead
    of rejecting the whole file. The last value in the `[KDE]` group wins, as in KConfig.
    """
    group = ""
    raw: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            group = line.removesuffix("[$i]")  # a group locked by the admin still applies
        elif group == "[KDE]" and "=" in line:
            key, _, value = line.partition("=")
            if key.strip() == "AnimationDurationFactor":
                raw = value.strip()
    if raw is None:
        return NORMAL
    try:
        value = float(raw)
    except ValueError:
        return NORMAL
    if value != value or value < 0:  # NaN or negative: not something Plasma writes
        return NORMAL
    return min(value, MAX_SCALE)


def _gnome_scale(output: str | None) -> float:
    return 0.0 if output is not None and output.strip() == "false" else NORMAL


def _ask_gsettings() -> str | None:
    gsettings = shutil.which("gsettings")
    if gsettings is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - a fixed command, no user input
            [gsettings, "get", "org.gnome.desktop.interface", "enable-animations"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=GSETTINGS_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("couldn't ask gsettings about animations: %s", exc)
        return None
    return result.stdout if result.returncode == 0 else None
