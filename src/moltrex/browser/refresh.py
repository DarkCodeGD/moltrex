# SPDX-License-Identifier: GPL-3.0-or-later
"""Matching a link the user clicked again to the download that's waiting for it (D73). Pure: no
I/O, no threads.

A signed link ran out, so Moltrex opened the page it came from and the user clicked the link
again. Its address is new by definition, so it can't be compared. What is left:

    the size    both known: must be equal to the byte. Two different files of exactly the same
                size from one site are rare enough; a different size is never the same file.
    the name    what the browser calls it, or the file name in the address
    the site    the page it was clicked on

    both sizes known   equal, and the name or the site agrees
    a size unknown     the name and the site both agree

Being wrong is recoverable: the engine checks the size, ETag and Last-Modified when it resumes,
and never joins two files together. Being strict is cheap too: a link that isn't recognised is
an ordinary catch, so the user is asked as usual.
"""

from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote, urlsplit

from moltrex.browser.pages import first_page
from moltrex.browser.question import site_of
from moltrex.core.job import Job
from moltrex.ipc import protocol

#: "ubuntu (1).iso": the browser's way out when the folder already has an "ubuntu.iso" (the copy
#: it was downloading itself, say). Firefox writes "ubuntu(1).iso".
_COPY = re.compile(r"\s?\(\d{1,3}\)(?=(\.[^.]+)?$)")

#: Addresses ending in these name a script, not the file it sends.
_SCRIPTS = frozenset({"php", "asp", "aspx", "jsp", "cgi", "do", "html", "htm"})


def page_for(download: protocol.Download) -> str | None:
    """The web page to go back to for a new link: the tab's page, else the referrer (often cut
    down to the site's front page by its Referrer-Policy, still the best there is)."""
    return first_page(download.page_url, download.referrer)


def matches(job: Job, download: protocol.Download) -> bool:
    """Whether this download is the file `job` is waiting for."""
    same_name = not _job_names(job).isdisjoint(_download_names(download))
    site = site_of(job.url, job.request.page or "", job.request.referrer or "")
    same_site = site != "" and site == site_of(
        download.final_url or download.url, download.page_url or "", download.referrer or ""
    )
    if job.size_total is not None and download.size is not None:
        return job.size_total == download.size and (same_name or same_site)
    return same_name and same_site


def _job_names(job: Job) -> set[str]:
    return {n for n in (_plain(job.filename), _from_url(job.url)) if n}


def _download_names(download: protocol.Download) -> set[str]:
    names = (_plain(download.filename), _from_url(download.url), _from_url(download.final_url))
    return {n for n in names if n}


def _plain(name: str | None) -> str:
    return _COPY.sub("", name or "").strip().casefold()


def _from_url(url: str | None) -> str:
    """The file name in an address, if its last part looks like one ("get", "latest" and
    "download.php" say nothing about which file it is)."""
    if not url:
        return ""
    try:
        name = unquote(posixpath.basename(urlsplit(url).path))
    except ValueError:
        return ""
    stem, _dot, ext = name.rpartition(".")
    return _plain(name) if stem and ext and ext.lower() not in _SCRIPTS else ""
