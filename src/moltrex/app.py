# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition root: the one place allowed to import every layer and wire them together.

Think of it as the switchboard. The core only knows the `Downloader` and `Store` interfaces;
this module plugs the real backends, the SQLite store, the IPC server and the Qt UI into
those sockets at startup. Keeping all the wiring here is what lets import-linter keep every
other package honest (golden rules 1, 2 and 8).

So far it wires logging and settings. The core + HTTP backend arrive during Phase 1, the UI in
Phase 2.
"""

from __future__ import annotations

import logging

from moltrex import __version__
from moltrex.logsetup import configure_logging, debug_requested
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile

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
    return 0
