# SPDX-License-Identifier: GPL-3.0-or-later
"""Redirects that never leak your logins (golden rule 4).

Download links bounce around: a GitHub release goes to a CDN, a file host goes to a signed
storage URL. A careless downloader carries everything along for the ride, so your GitHub session
cookie or API token ends up at whoever the link redirects to. This module follows redirects one
hop at a time and decides, for every hop, what that hop is allowed to see:

* **Cookies** come only from a per-download jar seeded with the browser's cookies, each scoped
  exactly as the browser scoped it (host-only or domain, path, secure). The jar picks what to
  send per request, so a cookie for github.test never reaches cdn.test. Cookies the servers set
  along the way go into the same jar under the same rules. There is never a raw `Cookie:` header.
* **Credentials** (`Authorization`, `X-Api-Key`, ... the same list redaction scrubs) are bound to
  the origin (scheme + host + port) they were given for, and every hop to another origin goes
  out without them. `https://user:pass@host/` turns into such a credential, and the userinfo
  leaves the URL.
* **Referer** follows the browser default, `strict-origin-when-cross-origin`: the full page URL
  for the same origin, only `scheme://host/` for other origins, and nothing on an https -> http
  hop. The page URL can carry tokens too.
* Only http(s) targets are followed (no `file://`, `ftp://` or `data:`), with at most `MAX_HOPS`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from http.cookies import Morsel
from typing import TYPE_CHECKING

import aiohttp
from yarl import URL

from moltrex.core.downloader import DownloadError
from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, JobError, RequestInfo
from moltrex.core.redact import SENSITIVE_HEADERS

if TYPE_CHECKING:
    from moltrex.backends.http.auth import LoginMiddleware

MAX_HOPS = 20  # what browsers allow
REDIRECTS = frozenset({301, 302, 303, 307, 308})

Origin = tuple[str, str, int | None]


def origin(url: URL) -> Origin:
    return (url.scheme.lower(), (url.host or "").lower(), url.explicit_port or url.port)


def split_credentials(url: URL, request: RequestInfo) -> tuple[URL, dict[str, str]]:
    """The URL without userinfo, and the origin-bound credential headers for it."""
    credentials = {
        k: v
        for k, v in request.headers
        if k.lower() in SENSITIVE_HEADERS
        and k.lower() not in ("cookie", "set-cookie", "proxy-authorization")
    }
    if url.user is not None:
        credentials["Authorization"] = aiohttp.encode_basic_auth(url.user, url.password or "")
        url = url.with_user(None)
    return url, credentials


def referrer_for(referrer: str | None, target: URL) -> str | None:
    """`strict-origin-when-cross-origin`, the default policy in every current browser."""
    if not referrer:
        return None
    try:
        ref = URL(referrer)
    except ValueError:
        return None
    if ref.scheme not in ("http", "https") or not ref.host:
        return None
    if ref.scheme == "https" and target.scheme == "http":
        return None  # never downgrade a secure page's address to plain http
    ref = ref.with_user(None).with_fragment(None)
    if origin(ref) == origin(target):
        return str(ref)
    return str(ref.origin()) + "/"


def cookie_jar(cookies: Iterable[BrowserCookie]) -> aiohttp.CookieJar:
    """A jar holding the browser's cookies with the browser's scoping.

    Every cookie is pinned to its host or domain. (aiohttp files a cookie given with neither
    under a "shared" key and sends it to EVERY host: exactly the leak this module exists to stop.)
    """
    jar = aiohttp.CookieJar(unsafe=True, quote_cookie=False)  # unsafe: IP hosts, as browsers do
    for cookie in cookies:
        host = cookie.domain.lstrip(".").lower()
        if not host or not cookie.name:
            continue
        morsel: Morsel[str] = Morsel()
        morsel.set(cookie.name, cookie.value, cookie.value)  # sent exactly as the browser had it
        morsel["path"] = cookie.path or "/"
        if cookie.secure:
            morsel["secure"] = True
        if not cookie.host_only:
            morsel["domain"] = host  # this host and its subdomains
        # host-only cookies get no domain attribute: the response URL's host becomes their only host
        jar.update_cookies({cookie.name: morsel}, URL.build(scheme="https", host=host, path="/"))
    return jar


def cookies_from_header(header: str, url: str) -> tuple[BrowserCookie, ...]:
    """A raw `Cookie:` header (all some browser APIs give) as host-only cookies for `url`'s host,
    the narrowest scope that's still correct."""
    host = URL(url).host or ""
    out: list[BrowserCookie] = []
    for part in header.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name:
            out.append(BrowserCookie(name, value, host))
    return tuple(out)


async def get(
    session: aiohttp.ClientSession,
    url: URL,
    *,
    headers: Mapping[str, str],
    credentials: Mapping[str, str],
    credential_origin: Origin,
    referrer: str | None,
    proxy: URL | None = None,
    login: LoginMiddleware | None = None,
) -> aiohttp.ClientResponse:
    """GET `url`, following redirects by hand under the rules above. Returns the final
    response (not a redirect), which the caller must close. `proxy` (an HTTP
    proxy, if any) applies to every hop. `login` answers 401s, on hops to its site only."""
    current = url
    for _hop in range(MAX_HOPS + 1):
        hop_headers = dict(headers)
        if origin(current) == credential_origin:
            hop_headers.update(credentials)
        if ref := referrer_for(referrer, current):
            hop_headers["Referer"] = ref
        response = await session.get(
            current,
            headers=hop_headers,
            allow_redirects=False,
            proxy=proxy,
            middlewares=(login,)
            if login is not None and str(current.origin()) == login.site
            else (),
        )
        if response.status not in REDIRECTS:
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise DownloadError(
                JobError(ErrorKind.BAD_REDIRECT, f"HTTP {response.status} without Location"),
                retryable=False,
            )  # fmt: skip
        target = current.join(URL(location))
        if target.scheme not in ("http", "https") or not target.host:
            raise DownloadError(
                JobError(
                    ErrorKind.BAD_REDIRECT, f"redirect to a {target.scheme or 'relative'} URL"
                ),
                retryable=False,
            )  # fmt: skip
        current = target  # (aiohttp never sends a #fragment)
    raise DownloadError(
        JobError(ErrorKind.REDIRECT_LOOP, f"more than {MAX_HOPS} redirects"),
        retryable=False,
    )  # fmt: skip
