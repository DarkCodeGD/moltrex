# SPDX-License-Identifier: GPL-3.0-or-later
"""Quitting really quits (D75). Qt's own quit asks every window to close first and gives up when
one refuses: after a single question from the browser, or with the window set to close to the
tray, Moltrex couldn't be quit at all (found by the owner, 2026-12-18)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

TIMEOUT = 60.0


@pytest.mark.parametrize(
    ("close", "window", "question", "how"),
    [
        ("quit", "visible", "answered", "tray"),  # the owner's
        ("quit", "visible", "answered", "close"),
        ("quit", "never", "open", "tray"),  # the browser's download goes on in the browser
        ("tray", "visible", "none", "tray"),  # the window closes to the tray
        ("tray", "hidden", "none", "tray"),
        ("ask", "visible", "none", "tray"),  # no "keep downloading?" either: they said quit
        pytest.param(
            *("ask", "visible", "open", "signal"),  # logging out
            marks=pytest.mark.skipif(sys.platform == "win32", reason="no SIGTERM to handle"),
        ),
    ],
)
def test_quitting_quits_whatever_is_on_screen(
    isolated_home: Path, close: str, window: str, question: str, how: str
) -> None:
    del isolated_home  # the child inherits the fake home
    done = subprocess.run(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "tests.ui.quit_child", close, window, question, how],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=TIMEOUT,
        check=False,
        cwd=Path(__file__).parents[2],
    )
    assert done.stdout.split() == ["quitting", "stopped"], done.stderr
    assert done.returncode == 0, done.stderr
