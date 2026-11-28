# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition root: the one place allowed to import every layer and wire them together.

Think of it as the switchboard. The core only knows the `Downloader` and `Store` interfaces;
this module plugs the real backends, the SQLite store, the IPC server and the Qt UI into
those sockets at startup. Keeping all the wiring here is what lets import-linter keep every
other package honest (golden rules 1, 2 and 8).

So far it wires logging, settings, the HTTP engine and the core (SQLite queue + settings file).
The UI arrives in Phase 2. Until then `run()` starts the engine, reports the queue and stops it
cleanly, which proves the wiring end to end.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from moltrex import __version__
from moltrex.backends.http import HttpDownloader
from moltrex.core.api import CoreAPI
from moltrex.core.downloader import Downloader
from moltrex.core.limits import HostLimiter
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.core.store import StoreError
from moltrex.logsetup import configure_logging, debug_requested
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.store.sqlite import QUEUE_FILE_NAME, SqliteJobStore

log = logging.getLogger(__name__)


def run(*, debug: bool = False) -> int:
    """Start Moltrex. Returns the process exit code."""
    debug = debug or debug_requested()
    log_dir = paths.log_dir()
    log_file = configure_logging(log_dir, debug=debug)
    log.info("Moltrex %s starting (log: %s)", __version__, log_file)

    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    settings, problems = settings_file.load()
    for problem in problems:
        log.warning("Settings: %s", problem)
    if not settings_file.path.exists():
        settings_file.save(settings)  # first run: a commented file people can find and edit
        log.info("Wrote default settings to %s", settings_file.path)
    if settings.advanced.debug_logging and not debug:
        configure_logging(log_dir, debug=True)
        log.debug("Debug logging enabled from settings")

    core = open_core(settings_file, settings)
    try:
        core.start()
    except StoreError as exc:
        log.error("%s", exc)
        return 1
    try:
        jobs = core.call(CoreAPI.list_jobs).result()
        log.info("Download queue loaded: %d job(s). No window yet (Phase 2).", len(jobs))
    finally:
        core.stop()
    return 0


def default_backends(limiter: HostLimiter) -> list[Downloader]:
    """The download backends, in priority order (yt-dlp, gallery-dl and torrents come later)."""
    return [HttpDownloader(limiter=limiter)]


def open_core(
    settings_file: SettingsFile,
    settings: Settings,
    *,
    backends: Sequence[Downloader] | None = None,
) -> CoreRunner:
    """Wire the real core: SQLite queue in the data dir, settings saved to `settings_file`,
    downloads into the system Downloads folder unless the settings say otherwise."""

    async def factory() -> CoreAPI:
        # opened on the core thread, inside the factory, so a slow disk never blocks the caller
        store, problems = SqliteJobStore.open(paths.data_dir() / QUEUE_FILE_NAME)
        for problem in problems:
            log.warning("Queue: %s", problem)
        limiter = HostLimiter(settings.connections.per_host)  # shared: core + every backend
        return await CoreAPI.open(
            store=store,
            backends=default_backends(limiter) if backends is None else backends,
            settings=settings,
            save_settings=settings_file.save,
            system_downloads=paths.downloads_dir(),
            limiter=limiter,
        )

    return CoreRunner(factory)
