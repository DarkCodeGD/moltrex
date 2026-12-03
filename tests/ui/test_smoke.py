# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2's smoke test: one download added, paused, resumed and finished through the window,
by the real HTTP engine from a local server, onto the disk byte for byte.

Everything between the click and the file is the shipping code: the Add dialog, the
controller, the core on its own thread, the scheduler, the HTTP engine and the SQLite queue.
Only the website is a stand-in (tests stay offline).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Iterator
from pathlib import Path

from pytestqt.qtbot import QtBot

from moltrex.app import open_core
from moltrex.backends.http import HttpDownloader
from moltrex.core.api import CoreAPI
from moltrex.core.job import JobState
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import Settings
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui.models import Role
from moltrex.ui.window import UiSession
from tests.integration.server import FakeDns, MisbehavingServer
from tests.ui.qt import click, item
from tests.ui.test_window import (
    WAIT_MS,
    dialog,
    inspector_name,
    open_add_dialog,
    press,
    row_of,
    state,
    window,
)

DATA = os.urandom(2 * 1024 * 1024)
NAME = "Fedora-KDE-Live-x86_64.iso"
SLOW = 32 * 1024  # bytes a second per connection: long enough to pause it mid-way


@contextlib.contextmanager
def website() -> Iterator[MisbehavingServer]:
    """The local test server, on its own thread and event loop (Qt and the core have theirs)."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="test-website", daemon=True)
    thread.start()
    server = MisbehavingServer()
    asyncio.run_coroutine_threadsafe(server.start(), loop).result(timeout=10)
    try:
        yield server
    finally:
        asyncio.run_coroutine_threadsafe(server.close(), loop).result(timeout=10)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=10)
        loop.close()


def test_add_pause_resume_and_finish_a_download_through_the_window(
    qtbot: QtBot, isolated_home: object
) -> None:
    del isolated_home
    with website() as server:
        url = server.url("mirror.test", server.add(NAME, DATA))
        server.max_speed[NAME] = SLOW
        engine = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns())
        core = open_core(
            SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME), Settings(), backends=[engine]
        )
        core.start()
        session = UiSession(core)
        try:
            assert session.ok, session.errors
            qtbot.waitUntil(lambda: session.model.loaded, timeout=WAIT_MS)
            win = window(session)

            # Add it, the way a person does: the Add dialog, a link, "Add download".
            open_add_dialog(qtbot, session)
            item(win, "linksField").setProperty("text", url)
            press(qtbot, session, "addButton")
            qtbot.waitUntil(lambda: session.model.rowCount() == 1, timeout=WAIT_MS)
            job_id = str(session.model.index(0, 0).data(Role.JOB_ID))
            qtbot.waitUntil(lambda: dialog(session).property("visible") is False)  # faded out
            click(win, row_of(session, job_id))
            qtbot.waitUntil(lambda: inspector_name(session) != "")

            def done_bytes() -> int:
                job = session.model.job(job_id)
                return 0 if job is None else job.size_done

            # Pause it mid-way, from the inspector.
            qtbot.waitUntil(lambda: done_bytes() > 0, timeout=WAIT_MS)
            press(qtbot, session, "pauseButton")
            qtbot.waitUntil(lambda: state(session, job_id) is JobState.PAUSED, timeout=WAIT_MS)
            stopped_at = done_bytes()
            assert 0 < stopped_at < len(DATA)
            qtbot.wait(300)
            assert done_bytes() == stopped_at  # paused means nothing moves

            # Resume it: it carries on from where it stopped, and finishes.
            requests_before = len(server.requests_for(NAME))
            server.max_speed.pop(NAME)  # full speed (the server reads it as a request starts)
            press(qtbot, session, "resumeButton")
            qtbot.waitUntil(lambda: state(session, job_id) is JobState.DONE, timeout=WAIT_MS)

            resumed = server.requests_for(NAME)[requests_before:]
            assert resumed and all(r.header("Range") for r in resumed)  # never from zero
            job = core.call(CoreAPI.get, job_id).result(timeout=10)
            assert job.target_dir is not None and job.filename == NAME
            assert (Path(job.target_dir) / NAME).read_bytes() == DATA
            qtbot.waitUntil(
                lambda: row_of(session, job_id).property("statusText") == "Finished",
                timeout=WAIT_MS,
            )
            assert inspector_name(session) == NAME
            assert session.errors == []
        finally:
            session.close()
            core.stop()
