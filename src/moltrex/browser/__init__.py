# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's side of the browser extension (Phase 3): the rules it hands out (D58) and the
sessions it serves (D59). Imports the core's settings model and talks to the socket only
through `ipc.server.Session`; the core never imports this package."""
