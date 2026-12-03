# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2's "Done when" numbers, measured in a process of their own: frame times with a busy
list, and memory while Moltrex waits in the tray.

    python -m tests.perf_probe frames [--seconds 5]
        200 queued + 10 downloading (the real HTTP engine, trickling from a local server), the
        window drawing nonstop with a running download open in the inspector: the longest
        frame and the event loop's worst lateness, after a one-second warm-up
    python -m tests.perf_probe idle
        200 downloads in the list, nothing running, the window hidden in the tray (shown when
        the desktop has no tray): the process's resident memory once it settles

It prints one JSON line. Everything lives in a fresh temp folder (settings, queue, downloads),
never the user's own, so it's safe on a real desktop: `QT_QPA_PLATFORM=wayland` measures the
real compositor and GPU, which is how the Done-when numbers are checked on Fedora KDE (D16).
tests/ui/test_performance.py runs it offscreen in CI.
"""

# ruff: noqa: T201 - printing IS this program's output protocol

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

QUEUED = 200
ACTIVE = 10
WARM_UP = 1.0


def isolate(folder: Path) -> None:
    """Every per-user folder Moltrex uses points into `folder` (the display stays the real one)."""
    for var in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        path = folder / var.lower()
        path.mkdir(parents=True, exist_ok=True)
        os.environ[var] = str(path)


def breakdown(top: int = 25) -> list[tuple[str, float]]:
    """Where the resident memory is, by mapped file (anonymous memory grouped), largest first."""
    sizes: dict[str, int] = {}
    name = "[anon]"
    for line in Path("/proc/self/smaps").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if parts and "-" in parts[0] and len(parts) >= 5 and not parts[0].endswith(":"):
            name = " ".join(parts[5:]) if len(parts) > 5 else "[anon]"  # paths may have spaces
        elif parts and parts[0] == "Rss:":
            sizes[name] = sizes.get(name, 0) + int(parts[1])
    ranked = sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)[:top]
    return [(Path(n).name if n.startswith("/") else n, round(kb / 1024, 1)) for n, kb in ranked]


def rss_mb() -> float:
    """Resident memory, from /proc (Linux)."""
    for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    raise OSError("no VmRSS in /proc/self/status")


class Website:
    """The local test server on a thread of its own (Qt and the core have theirs)."""

    def __init__(self) -> None:
        from tests.integration.server import MisbehavingServer

        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.server = MisbehavingServer()
        asyncio.run_coroutine_threadsafe(self.server.start(), self.loop).result(timeout=10)

    def close(self) -> None:
        asyncio.run_coroutine_threadsafe(self.server.close(), self.loop).result(timeout=10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["frames", "idle"])
    parser.add_argument("--seconds", type=float, default=5.0)
    parser.add_argument(
        "--tray",
        action="store_true",
        help="act as if the desktop has a tray (offscreen has none): the login start waits there",
    )
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="moltrex-probe-") as tmp:
        isolate(Path(tmp))
        result = measure(args.mode, args.seconds, Path(tmp), tray=True if args.tray else None)
    print(json.dumps(result))
    return 0


def measure(mode: str, seconds: float, folder: Path, *, tray: bool | None) -> dict[str, object]:
    # Imported here: after `isolate`, so platformdirs sees the temp folders.
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication

    from moltrex.app import open_core
    from moltrex.core.api import CoreAPI
    from moltrex.core.job import JobState
    from moltrex.core.limits import HostLimiter
    from moltrex.core.settings import Settings, with_changes
    from moltrex.platform import paths
    from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
    from moltrex.ui.window import UiSession

    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    downloads = folder / "Downloads"
    downloads.mkdir()
    settings = with_changes(
        Settings(),
        {
            "downloads": {"folder": str(downloads), "max_simultaneous": ACTIVE},
            "connections": {"per_download": 1},  # ten slow streams, as from ten websites
            "app": {"welcomed": True},
        },
    )
    website: Website | None = None
    backends = None
    if mode == "frames":
        from moltrex.backends.http import HttpDownloader
        from tests.integration.server import FakeDns

        website = Website()
        backends = [HttpDownloader(limiter=HostLimiter(64), resolver=FakeDns())]
    core = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME), settings, backends=backends
    )
    core.start()

    def spin(until: float) -> None:
        while time.monotonic() < until:
            app.processEvents()
            time.sleep(0.002)

    def wait_for(check: object, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while not check():  # type: ignore[operator]
            if time.monotonic() > deadline:
                raise TimeoutError("the probe's setup took too long")
            spin(time.monotonic() + 0.02)

    try:
        if website is not None:
            path = website.server.add("Fedora-KDE-Live-x86_64.iso", os.urandom(16 * 1024 * 1024))
            url = website.server.url("mirror.test", path)
            for i in range(QUEUED + ACTIVE):  # ~120 KB/s each: running for minutes
                core.call(CoreAPI.add, f"{url}?bps=120000&n={i}").result(timeout=10)
        else:
            for i in range(QUEUED):
                core.call(CoreAPI.add, f"https://mirror.test/file-{i}.iso", paused=True).result(
                    timeout=10
                )
        session = UiSession(core, background=(mode == "idle"), tray=tray)
        assert session.ok, session.errors
        wait_for(lambda: session.model.loaded)

        if mode == "idle":
            spin(time.monotonic() + 3.0)  # settle: the first snapshot, the tray, the caches
            idle = {
                "mode": mode,
                "jobs": session.model.rowCount(),
                "rss_mb": round(rss_mb(), 1),
                "window_built": session.window is not None,  # D55: not while in the tray
                "platform": QGuiApplication.platformName(),
            }
            if os.environ.get("MOLTREX_PROBE_BREAKDOWN"):
                idle["breakdown"] = breakdown()
            session.close()
            return idle

        def running() -> list[str]:
            jobs = core.call(CoreAPI.list_jobs).result(timeout=10)
            return [j.id for j in jobs if j.state is JobState.RUNNING and j.size_done > 0]

        wait_for(lambda: len(running()) == ACTIVE)
        window = session.window
        assert window is not None
        window.setProperty("selectedId", running()[0])  # the inspector and its live graph

        frames: list[float] = []
        lag: list[float] = []
        # Recorded on whichever thread renders: a plain list append is safe there.
        window.frameSwapped.connect(lambda: frames.append(time.perf_counter()))
        redraw = QTimer(interval=4)  # draw nonstop: every frame counts, not only changed ones
        redraw.timeout.connect(window.update)
        redraw.start()
        last = [time.perf_counter()]

        def tick() -> None:
            now = time.perf_counter()
            lag.append(now - last[0] - 0.010)
            last[0] = now

        loop_timer = QTimer(interval=10)
        loop_timer.timeout.connect(tick)
        loop_timer.start()
        spin(time.monotonic() + WARM_UP)
        frames.clear()
        lag.clear()
        last[0] = time.perf_counter()
        spin(time.monotonic() + seconds)
        redraw.stop()
        loop_timer.stop()
        gaps = sorted(b - a for a, b in itertools.pairwise(frames))
        still_running = len(running())
        session.close()
        return {
            "mode": mode,
            "jobs": QUEUED + ACTIVE,
            "running": still_running,
            "frames": len(frames),
            "max_frame_ms": round(max(gaps) * 1000, 1),
            "p99_frame_ms": round(gaps[int(len(gaps) * 0.99)] * 1000, 1),
            "max_loop_lag_ms": round(max(lag) * 1000, 1),
            "platform": QGuiApplication.platformName(),
        }
    finally:
        core.stop()
        if website is not None:
            website.close()


if __name__ == "__main__":
    sys.exit(main())
