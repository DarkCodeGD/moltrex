# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole stack in one process: CoreAPI -> scheduler -> real HTTP engine -> test server."""

from __future__ import annotations

import os
from pathlib import Path

from moltrex.backends.http import HttpDownloader
from moltrex.core.api import CoreAPI
from moltrex.core.events import JobChanged, JobProgress
from moltrex.core.job import JobState
from moltrex.core.settings import Settings, with_changes
from tests.fakes import EventLog, MemoryJobStore
from tests.integration.server import FakeDns, MisbehavingServer, PeakLimiter

DATA = os.urandom(3 * 1024 * 1024)


async def test_add_through_coreapi_downloads_with_the_real_engine(
    server: MisbehavingServer, tmp_path: Path
) -> None:
    limiter = PeakLimiter(16)
    engine = HttpDownloader(limiter=limiter, resolver=FakeDns(), min_split=64 * 1024)
    cfg = with_changes(Settings(), {"connections": {"per_download": 4}})
    api = await CoreAPI.open(
        store=MemoryJobStore(),
        backends=[engine],
        settings=cfg,
        save_settings=lambda s: None,
        system_downloads=tmp_path,
        limiter=limiter,
    )
    log = EventLog()
    api.subscribe(log)
    try:
        url = server.url(
            "github.test",
            "/r?to=" + server.url("cdn.test", server.add("app.AppImage", DATA) + "?bps=2000000"),
        )
        job = await api.add(url)
        assert job.backend == "http"

        def finished() -> bool:
            return any(
                isinstance(e, JobChanged) and e.job.id == job.id and e.job.state is JobState.DONE
                for e in log.events
            )

        await log.wait_for(finished)
    finally:
        await api.shutdown()
    done = next(
        e.job for e in log.events if isinstance(e, JobChanged) and e.job.state is JobState.DONE
    )
    assert (tmp_path / "Programs" / "app.AppImage").read_bytes() == DATA  # sorted (D30)
    assert done.filename == "app.AppImage" and done.size_done == len(DATA)
    assert done.target_dir == str(tmp_path / "Programs") and not done.organise
    assert engine.settings.connections.per_download == 4  # configure() reached the backend
    # the probe counts against the host it first connects to; then 4 at once on the CDN
    assert limiter.peak == {"github.test": 1, "cdn.test": 4}


async def test_change_folder_moves_a_paused_download_with_the_real_engine(
    server: MisbehavingServer, tmp_path: Path
) -> None:
    """The error card's "Choose another folder", end to end: the partial file in the old
    folder is deleted by the real engine, and the download starts over in the new one."""
    engine = HttpDownloader(limiter=PeakLimiter(16), resolver=FakeDns(), min_split=64 * 1024)
    cfg = with_changes(Settings(), {"connections": {"per_download": 4}})
    full, usb = tmp_path / "full", tmp_path / "usb"
    api = await CoreAPI.open(
        store=MemoryJobStore(),
        backends=[engine],
        settings=cfg,
        save_settings=lambda s: None,
        system_downloads=full,
    )
    log = EventLog()
    api.subscribe(log)
    try:
        job = await api.add(server.url("cdn.test", server.add("big.iso", DATA) + "?bps=500000"))
        await log.wait_for(
            lambda: any(isinstance(e, JobProgress) and e.size_done for e in log.events)
        )
        paused = await api.pause(job.id)
        assert paused.state is JobState.PAUSED
        assert list(full.rglob("*.part")), "the partial file should be in the old folder"
        asked = len(server.requests_for("big.iso"))

        moved = await api.change_folder(job.id, str(usb))
        assert moved.state is JobState.PAUSED and moved.backend_state is None
        assert not list(full.rglob("*.part"))
        await api.resume(job.id)
        await log.wait_for(
            lambda: any(
                isinstance(e, JobChanged) and e.job.id == job.id and e.job.state is JobState.DONE
                for e in log.events
            )
        )
    finally:
        await api.shutdown()
    assert (usb / "big.iso").read_bytes() == DATA  # the user's folder: not sorted
    assert not any(s.header("If-Range") for s in server.requests_for("big.iso")[asked:])
