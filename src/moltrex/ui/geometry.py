# SPDX-License-Identifier: GPL-3.0-or-later
"""The window's size between runs: `~/.local/state/moltrex/window.json`.

It's state, not a setting (nobody edits it, and settings.toml stays the user's file), so it
lives in the XDG state folder next to the logs. Wayland doesn't let apps place windows, so
only the size is kept, and whether the window was maximized. Reading is forgiving: a missing,
broken or absurd file gives the default size. Writing goes through a temp file and a rename,
so a crash mid-write can't leave half a file behind.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from moltrex.platform import paths

log = logging.getLogger(__name__)

FILE_NAME = "window.json"


@dataclass(frozen=True, slots=True)
class WindowSize:
    width: int = 1360
    height: int = 820
    maximized: bool = False


def default_file() -> Path:
    return paths.state_dir() / FILE_NAME


def load(path: Path) -> WindowSize:
    """The saved size, or the default one when there's none worth using."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return WindowSize()
    except (OSError, ValueError) as exc:
        log.warning("Couldn't read the window's size (%s); using the default", exc)
        return WindowSize()
    if not isinstance(saved, dict):
        return WindowSize()
    width, height, maximized = saved.get("width"), saved.get("height"), saved.get("maximized")
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        return WindowSize()
    return WindowSize(width, height, maximized is True)


def save(path: Path, size: WindowSize) -> None:
    """Remember `size`. A failure is logged, never raised: losing a window size is harmless."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(asdict(size)), encoding="utf-8")
        Path(temp).replace(path)
    except OSError as exc:
        log.warning("Couldn't save the window's size: %s", exc)
