# SPDX-License-Identifier: GPL-3.0-or-later
"""What happens to a download the browser started (D57, D58): the rules' verdict, and what may
cross into the core with it. Pure: no I/O, no threads.

The extension judges with its cached copy of the rules first; the app judges again with the
current ones (it owns them). Both follow the same order, pinned by the cases in
`docs/protocol-rules-cases.json`, which pytest and vitest both run:

    1. a private window, unless `private_windows`          -> leave
    2. the site's rule (longest match; never beats always) -> never: leave, always: take
    3. `when` is "leave"                                   -> leave
    4. a file type in `skip_types`                         -> leave
    5. a known size under `min_size`                       -> leave
    6. `when`                                              -> "take" or "ask"

The site is the page the download was clicked on (`question.site_of`), so "Do the same for
github.com" holds for a release whose file comes from a CDN.
"""

from __future__ import annotations

import logging
import posixpath
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import unquote, urlsplit

from moltrex.browser.question import site_of
from moltrex.browser.refresh import page_for
from moltrex.browser.rules import KIB
from moltrex.core.job import BrowserCookie, RequestInfo
from moltrex.core.settings import BrowserSettings
from moltrex.ipc import protocol

log = logging.getLogger(__name__)

Action = Literal["ask", "take", "leave"]


@dataclass(frozen=True, slots=True)
class Verdict:
    action: Action
    site: str  # what "Do the same for <site>" means, and what the site rules matched


def judge(rules: BrowserSettings, download: protocol.Download) -> Verdict:
    """The rules' answer for one download, in the documented order (see the module's doc)."""
    site = site_of(download.url, download.page_url or "", download.referrer or "")

    def verdict(action: Action) -> Verdict:
        return Verdict(action, site)

    if download.private and not rules.private_windows:
        return verdict("leave")
    match site_mode(rules, site):
        case "never":
            return verdict("leave")
        case "always":
            return verdict("take")
        case None:
            pass
    if rules.when == "leave":
        return verdict("leave")
    kind = file_type(download.filename, download.final_url or download.url)
    if kind and kind in _words(rules.skip_types, file_types=True):
        return verdict("leave")
    if download.size is not None and download.size < rules.min_size_kib * KIB:
        return verdict("leave")
    return verdict("take" if rules.when == "take" else "ask")


def site_mode(rules: BrowserSettings, site: str) -> Literal["always", "never"] | None:
    """The rule for `site`: the longest listed site that covers it (itself or a parent
    domain). The same site in both lists is "never": never wins."""
    best: tuple[int, Literal["always", "never"]] | None = None
    for mode, listed in (("never", rules.never_sites), ("always", rules.always_sites)):
        for rule in _words(listed):
            if covers(rule, site) and (best is None or len(rule) > best[0]):
                best = (len(rule), mode)  # pyright: ignore[reportAssignmentType]
    return None if best is None else best[1]


def covers(rule: str, site: str) -> bool:
    """A site rule covers the site itself and its subdomains."""
    site = site.lower()
    return site == rule or site.endswith("." + rule)


def file_type(filename: str | None, url: str) -> str:
    """The extension that `skip_types` compares, lower case: from the browser's name for the
    file, else the address's last path segment. "" when there is none."""
    name = filename or unquote(posixpath.basename(urlsplit(url).path))
    stem, dot, ext = name.rpartition(".")
    return ext.lower() if dot and stem.strip(".") and ext else ""


def address(download: protocol.Download) -> str:
    """What Moltrex downloads: where the browser's download actually came from. Chromium's
    `url` starts the redirect chain, and a page's meta refresh counts as a redirect, so it can
    be the HTML page that led to the file (found end to end, D65)."""
    return download.final_url or download.url


def remembered(rules: BrowserSettings, site: str, *, moltrex: bool) -> dict[str, str]:
    """The `[browser]` change for "Do the same for <site> from now on": the site joins the
    Always list (or Never) and leaves the other one."""
    always = [s for s in _words(rules.always_sites) if s != site]
    never = [s for s in _words(rules.never_sites) if s != site]
    (always if moltrex else never).append(site)
    return {"always_sites": " ".join(always), "never_sites": " ".join(never)}


# --- what crosses into the core (golden rule 4) --------------------------------------------------


def cookies_for(download: protocol.Download) -> tuple[BrowserCookie, ...]:
    """The cookies the browser sent that it would send to the download's own address or where
    it ended up (RFC 6265 domain-match). The extension already sends only those; the app checks
    again and drops any other, logging only how many."""
    hosts = {h for h in (_host(download.url), _host(download.final_url)) if h}
    kept = tuple(
        BrowserCookie(
            c.name,
            c.value,
            c.domain,
            c.path or "/",
            secure=c.secure,
            host_only=c.host_only,
            expires=c.expires,
        )
        for c in download.cookies
        if any(_domain_match(host, c.domain, host_only=c.host_only) for host in hosts)
    )
    if dropped := len(download.cookies) - len(kept):
        log.warning("Dropped %d cookie(s) the browser sent for other sites", dropped)
    return kept


def request_for(download: protocol.Download) -> RequestInfo:
    """How the browser asked, so the server sees the same request: its page as the referrer,
    its user agent and language. The page itself stays here, for when the link expires (D73)."""
    headers = dict(download.headers)
    language = headers.get("accept-language")
    return RequestInfo(
        referrer=download.referrer,
        user_agent=headers.get("user-agent"),
        headers=(("Accept-Language", language),) if language else (),
        page=page_for(download),
        private=download.private,
    )


def _domain_match(host: str, domain: str, *, host_only: bool) -> bool:
    domain = domain.lstrip(".").lower()
    if not domain:
        return False
    if host == domain:
        return True
    return not host_only and host.endswith("." + domain) and not _is_ip(host)


def _host(url: str | None) -> str:
    if not url:
        return ""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:  # a broken address: it has no host to match
        return ""


def _is_ip(host: str) -> bool:
    return ":" in host or host.replace(".", "").isdigit()


def _words(value: str, *, file_types: bool = False) -> list[str]:
    words: Iterable[str] = (w.lower() for w in value.split())
    if file_types:
        words = (w.removeprefix(".") for w in words)
    return list(dict.fromkeys(words))
