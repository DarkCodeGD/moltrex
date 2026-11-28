# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition root: the one place allowed to import every layer and wire them together.

Think of it as the switchboard. The core only knows the `Downloader` and `Store` interfaces;
this module plugs the real backends, the SQLite store, the IPC server and the Qt UI into
those sockets at startup. Keeping all the wiring here is what lets import-linter keep every
other package honest (golden rules 1, 2 and 8).

So far it wires logging. The core + HTTP backend arrive during Phase 1, the UI in Phase 2.
"""

from __future__ import annotations

import logging

from moltrex import __version__
from moltrex.logsetup import configure_logging, debug_requested
from moltrex.platform import paths

log = logging.getLogger(__name__)


def run(*, debug: bool = False) -> int:
    """Start Moltrex. Returns the process exit code."""
    log_file = configure_logging(paths.log_dir(), debug=debug or debug_requested())
    log.info("Moltrex %s starting (log: %s)", __version__, log_file)
    return 0
