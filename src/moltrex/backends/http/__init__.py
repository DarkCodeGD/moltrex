# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP(S) download engine (D4): multi-connection, resumable, crash-safe."""

from moltrex.backends.http.engine import HttpDownloader

__all__ = ["HttpDownloader"]
