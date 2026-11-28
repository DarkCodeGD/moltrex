# SPDX-License-Identifier: GPL-3.0-or-later
"""The composition root wires the REAL pieces: SQLite queue, settings.toml, the core thread."""

from __future__ import annotations

import sqlite3
import threading

from moltrex.app import open_core, run
from moltrex.core.api import CoreAPI
from moltrex.core.events import CoreEvent, JobChanged
from moltrex.core.job import JobState
from moltrex.core.settings import Settings
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.store.sqlite import QUEUE_FILE_NAME
from tests.fakes import FakeDownloader

PAYLOAD = b"moltrex" * 1000
WAIT = 5.0


def test_queue_and_settings_survive_an_app_restart() -> None:
    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    core = open_core(settings_file, Settings(), backends=[FakeDownloader(PAYLOAD)])
    core.start()
    finished = threading.Event()

    def on_event(event: CoreEvent) -> None:
        if isinstance(event, JobChanged) and event.job.state is JobState.DONE:
            finished.set()

    core.api.subscribe(on_event)
    try:
        job = core.call(CoreAPI.add, "fake://h/keep", filename="keep.bin").result(WAIT)
        core.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 5}}).result(WAIT)
        assert finished.wait(WAIT)
    finally:
        core.stop()

    assert (paths.downloads_dir() / "Other" / "keep.bin").read_bytes() == PAYLOAD  # sorted (D30)
    reloaded, problems = settings_file.load()
    assert problems == [] and reloaded.downloads.max_simultaneous == 5

    again = open_core(settings_file, reloaded, backends=[FakeDownloader(PAYLOAD)])
    again.start()
    try:
        jobs = again.call(CoreAPI.list_jobs).result(WAIT)
        assert [(j.id, j.state, j.filename) for j in jobs] == [(job.id, JobState.DONE, "keep.bin")]
    finally:
        again.stop()


def test_run_creates_the_queue_and_exits_cleanly() -> None:
    assert run() == 0
    assert (paths.data_dir() / QUEUE_FILE_NAME).exists()


def test_run_refuses_a_queue_from_a_newer_moltrex() -> None:
    db = paths.data_dir() / QUEUE_FILE_NAME
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    assert run() == 1
    with sqlite3.connect(db) as check:
        assert check.execute("PRAGMA user_version").fetchone() == (999,)  # untouched
