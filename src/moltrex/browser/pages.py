# SPDX-License-Identifier: GPL-3.0-or-later
"""The web page a download came from, to go back to when its link expires (D73). Pure, and free
of the protocol, so the window may use it too (its button opens the page)."""

from __future__ import annotations

from urllib.parse import urlsplit

from moltrex.core.job import Job


def page_of(job: Job) -> str:
    """Where to send the user for a new link: the page it came from; the link itself when no
    page is known (a pasted one), since the site may let the browser in where it refused us."""
    return first_page(job.request.page, job.request.referrer) or job.url


def has_page(job: Job) -> bool:
    return first_page(job.request.page, job.request.referrer) is not None


def first_page(*urls: str | None) -> str | None:
    """The first of these that a browser may be asked to open."""
    return next((url for url in urls if url and is_web_page(url)), None)


def is_web_page(url: str | None) -> bool:
    """An address a browser may be asked to open: never `file:`, `javascript:` or an app's own."""
    if not url:
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False
