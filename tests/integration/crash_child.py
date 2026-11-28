# SPDX-License-Identifier: GPL-3.0-or-later
"""A Moltrex core in its own process, so a test can kill -9 it and start another.

It runs the real composition root, `app.open_core`: SQLite queue and settings in the
(test-isolated) data dirs, the CoreRunner thread, the scheduler and the HTTP engine. There are
only two test knobs, both on the engine: FakeDns, so `*.test` hosts reach the test server, and
a short checkpoint interval, so a test doesn't wait 3 s for the first one.

    python -m tests.integration.crash_child add <url> [per_download]
        queue <url> and download it
    python -m tests.integration.crash_child resume
        start up, let crash recovery requeue whatever was running, and finish it

It prints one line per event (`added <id>`, `state <STATE>`, `progress <done>`) and exits 0
once every job is DONE, or 1 if one FAILED.
"""

# ruff: noqa: T201 - printing IS this program's output protocol

from __future__ import annotations

import sys
import threading

from moltrex import app
from moltrex.backends.http import HttpDownloader
from moltrex.core.api import CoreAPI
from moltrex.core.events import CoreEvent, JobChanged, JobProgress
from moltrex.core.job import JobState
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import with_changes
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from tests.integration.server import FakeDns

CHECKPOINT_EVERY = 0.2


def main(argv: list[str]) -> int:
    mode = argv[0]
    per_download = int(argv[2]) if mode == "add" and len(argv) > 2 else 8
    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    settings, _problems = settings_file.load()
    settings = with_changes(settings, {"connections": {"per_download": per_download}})
    engine = HttpDownloader(
        limiter=HostLimiter(settings.connections.per_host),
        resolver=FakeDns(),
        checkpoint_every=CHECKPOINT_EVERY,
    )
    core = app.open_core(settings_file, settings, backends=[engine])
    core.start()

    finished = threading.Event()
    failed: list[str] = []

    def on_event(event: CoreEvent) -> None:  # runs on the core thread
        if isinstance(event, JobProgress):
            print(f"progress {event.size_done}", flush=True)
        elif isinstance(event, JobChanged):
            print(f"state {event.job.state.name}", flush=True)
            if event.job.state is JobState.FAILED:
                failed.append(event.job.error.detail if event.job.error else "?")
                finished.set()
            elif event.job.state is JobState.DONE:
                finished.set()

    core.api.subscribe(on_event)
    try:
        if mode == "add":
            job = core.call(CoreAPI.add, argv[1]).result()
            print(f"added {job.id}", flush=True)
        jobs = core.call(CoreAPI.list_jobs).result()
        if all(j.state is JobState.DONE for j in jobs):  # it finished before we subscribed
            finished.set()
        finished.wait()
    finally:
        core.stop()
    if failed:
        print(f"failed {failed[0]}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
