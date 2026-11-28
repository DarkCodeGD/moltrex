# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition root: the one place allowed to import every layer and wire them together.

Think of it as the switchboard. The core only knows the `Downloader` and `Store` interfaces;
this module plugs the real backends, the SQLite store, the IPC server and the Qt UI into
those sockets at startup. Keeping all the wiring here is what lets import-linter keep every
other package honest (golden rules 1, 2 and 8).

Phase 0: nothing to wire yet. Phase 1 adds the core + HTTP backend, Phase 2 the UI.
"""

from __future__ import annotations


def run(argv: list[str]) -> int:
    """Start Moltrex. Returns the process exit code."""
    del argv  # no options yet; the real startup lands in Phase 1/2
    return 0
