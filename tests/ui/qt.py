# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers for the Qt tests."""

from __future__ import annotations

from typing import Any

from pytestqt.wait_signal import SignalBlocker


def args(blocker: SignalBlocker) -> list[Any]:
    """What the awaited signal carried (pytest-qt types it as Optional until it fires)."""
    assert blocker.args is not None, "the signal never fired"
    return blocker.args
