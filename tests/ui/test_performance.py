# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2's "Done when" budgets, measured by tests/perf_probe.py in a process of its own.

Offscreen here (CI); the same probe on the real desktop (`QT_QPA_PLATFORM=wayland`) is how the
numbers are checked on Fedora KDE. The results are recorded in ROADMAP.md.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

FRAME_BUDGET_MS = 50.0


def probe(*args: str) -> dict[str, object]:
    done = subprocess.run(  # noqa: S603 - our own probe, fixed arguments
        [sys.executable, "-m", "tests.perf_probe", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.linux  # the probe's HTTP website and /proc: the budget is Linux's (D15, D16)
def test_200_queued_and_10_downloading_never_hold_up_a_frame(isolated_home: object) -> None:
    del isolated_home
    result = probe("frames", "--seconds", "3")
    assert result["running"] == 10 and result["jobs"] == 210
    assert int(str(result["frames"])) > 60, result  # it really drew, all along
    assert float(str(result["max_frame_ms"])) < FRAME_BUDGET_MS, result
    assert float(str(result["max_loop_lag_ms"])) < FRAME_BUDGET_MS, result


MEMORY_BUDGET_MB = 150.0


@pytest.mark.linux  # resident memory read from /proc
def test_waiting_in_the_tray_stays_under_150_mb(isolated_home: object) -> None:
    """A login start with 200 downloads in the list: just the tray and the core, no window
    (D55), since building one loads the GPU drivers."""
    del isolated_home
    result = probe("idle", "--tray")
    assert result["jobs"] == 200 and result["window_built"] is False, result
    assert float(str(result["rss_mb"])) < MEMORY_BUDGET_MB, result
