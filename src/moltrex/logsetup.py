# SPDX-License-Identifier: GPL-3.0-or-later
"""Logging setup: rotating private log files, with every line scrubbed of secrets.

Everything in Moltrex logs through the standard `logging` module (`logging.getLogger(__name__)`).
This module only decides where those lines go and makes sure they're safe there:

* **Redaction at the formatter.** `RedactingFormatter` runs the *final* text through
  `redact_text()`, after the message args are merged and the traceback is rendered. A signed URL
  inside an exception message gets scrubbed too, not just the ones we log on purpose.
* **Private files.** Log files are created 0600 inside a 0700 folder. Even scrubbed logs reveal
  what you downloaded and from where, so other users on the machine have no business reading them.
* **Bounded size.** 5 files of 5 MB at most, so a chatty debug session can't fill the disk.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from moltrex.core.redact import redact_text

LOG_FILE_NAME = "moltrex.log"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
DEBUG_ENV = "MOLTREX_DEBUG"

_OURS = "_moltrex_handler"  # marks handlers we installed, so reconfiguring replaces only ours


class RedactingFormatter(logging.Formatter):
    """A formatter whose output (message + traceback) never contains recognisable secrets."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class PrivateRotatingFileHandler(RotatingFileHandler):
    """A RotatingFileHandler whose files, rotated ones included, are created with mode 0600."""

    def _open(self):  # type: ignore[override]  # signature differs between typeshed versions
        # Create the file with 0600 *before* the stdlib opens it, so there's no window where
        # it exists with the umask's default (usually 0644) permissions.
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.close(fd)
        return super()._open()


def debug_requested() -> bool:
    """True when MOLTREX_DEBUG is set to anything other than empty/0/false."""
    return os.environ.get(DEBUG_ENV, "").strip().lower() not in {"", "0", "false", "no"}


def configure_logging(
    log_dir: Path,
    *,
    debug: bool = False,
    console: bool = True,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
    file_name: str = LOG_FILE_NAME,
) -> Path:
    """Install Moltrex's log handlers on the root logger and return the log file's path.

    Safe to call again (e.g. when the user flips the debug toggle): it replaces the handlers
    it installed before and leaves anyone else's alone. Another process writing logs at the
    same time (the browser's host stub) uses its own `file_name`: two processes rotating one
    file would lose lines.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):  # best effort on filesystems without POSIX modes
        log_dir.chmod(0o700)
    log_file = log_dir / file_name

    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _OURS, False)]:
        root.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter(LOG_FORMAT)
    file_handler = PrivateRotatingFileHandler(
        log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG if debug else logging.INFO)
    handlers: list[logging.Handler] = [file_handler]

    if console:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.DEBUG if debug else logging.WARNING)
        handlers.append(stream_handler)

    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _OURS, True)
        root.addHandler(handler)

    root.setLevel(logging.DEBUG if debug else logging.INFO)
    logging.captureWarnings(True)  # route warnings.warn() through the same scrubbed handlers
    return log_file
