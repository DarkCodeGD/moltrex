# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Copy a bug report" fix (D31): what a developer needs, and nothing private (rule 4).

It holds Moltrex's version, the system, the error's kind, its sentence and its raw detail, and
the website as `scheme://host` only. Never the full link (signed download links carry
tokens in their path and query), never a file name, folder, cookie or user name.
"""

from __future__ import annotations

import os
import platform as pyplatform
from urllib.parse import urlsplit

from PySide6 import __version__ as pyside_version

from moltrex import __version__
from moltrex.core.job import Job

ISSUES_URL = "https://github.com/DarkCodeGD/moltrex/issues"


def bug_report(job: Job, *, system: str | None = None) -> str:
    """Plain text to paste into a new issue."""
    error = job.error
    parts = urlsplit(job.url)
    site = f"{parts.scheme}://{parts.hostname}" if parts.hostname else parts.scheme or "?"
    lines = [
        f"Moltrex {__version__}",
        f"System: {system or _system()}",
        f"Python {pyplatform.python_version()}, PySide6 {pyside_version}",
        f"Website: {site}",
    ]
    if error is not None:
        lines += [
            f"Problem: {error.kind.value} ({error.message})",
            f"Details: {error.detail or '-'}",
        ]
    lines += ["", "What I did before it happened:", ""]
    return "\n".join(lines)


def _system() -> str:
    try:
        name = pyplatform.freedesktop_os_release().get("PRETTY_NAME", "")
    except OSError:
        name = ""
    name = name or f"{pyplatform.system()} {pyplatform.release()}"
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    session = os.environ.get("XDG_SESSION_TYPE", "")
    extra = ", ".join(x for x in (desktop, session) if x)
    return f"{name} ({extra})" if extra else name
