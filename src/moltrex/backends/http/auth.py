# SPDX-License-Identifier: GPL-3.0-or-later
"""Site logins: answering an HTTP 401 with the user's username and password (D33).

A site that wants a login replies 401 with a `WWW-Authenticate` challenge. Without a login the
engine raises `LoginRequiredError` (the core asks the user). With one, `LoginMiddleware` answers
the challenge, on requests to the site that asked and nowhere else (`redirects.get` attaches it
per hop, by origin):

* **Digest** whenever the server offers it (aiohttp's DigestAuthMiddleware): the password itself
  never crosses the wire, only a hash bound to the server's nonce.
* **Basic** only when that's what the server asks for. Basic sends the password in plain base64,
  so it's never sent up front to a server that might have taken Digest.

After the first challenge, the download's other connections answer up front, so eight
connections don't cost eight extra round trips.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import aiohttp
from aiohttp import hdrs
from yarl import URL

from moltrex.core.downloader import LoginRequiredError
from moltrex.core.job import SiteLogin

_REALM = re.compile(r'realm\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))', re.IGNORECASE)
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
# A challenge starts with its scheme: a token at the start or after a comma that, unlike an
# auth-param (`name=value`), isn't followed by "=".
_SCHEME = re.compile(r"(?:^|,)\s*([A-Za-z][\w-]*)(?!\s*=)(?=\s|,|$)")


def site_of(url: URL) -> str:
    """The origin as a login is bound to it: "https://host" or "http://host:8080"."""
    return str(url.origin())


def challenges(response: aiohttp.ClientResponse) -> list[str]:
    """Every WWW-Authenticate header of a 401 (a server may send several)."""
    return response.headers.getall(hdrs.WWW_AUTHENTICATE, [])


def schemes(challenges: Iterable[str]) -> set[str]:
    """The auth schemes the challenges offer, lower case ("basic", "digest", ...)."""
    found: set[str] = set()
    for challenge in challenges:
        bare = _QUOTED.sub('""', challenge)  # a realm like "a, b" mustn't look like a challenge
        found.update(m.group(1).lower() for m in _SCHEME.finditer(bare))
    return found


def realm_of(challenges: Iterable[str]) -> str | None:
    """The first challenge's realm: the server's own label for the protected area."""
    for challenge in challenges:
        if match := _REALM.search(challenge):
            quoted, token = match.groups()
            return re.sub(r"\\(.)", r"\1", quoted) if quoted is not None else token
    return None


def login_required(response: aiohttp.ClientResponse, login: SiteLogin | None) -> LoginRequiredError:
    """The 401 as the core needs it. `rejected` when we sent a login for this very site."""
    site = site_of(response.url)
    offered = ", ".join(sorted(schemes(challenges(response)))) or "none"
    return LoginRequiredError(
        site,
        realm_of(challenges(response)),
        rejected=login is not None and login.site == site,
        detail=f"HTTP 401 {response.reason or 'Unauthorized'} from {site} (offers: {offered})",
    )


class LoginMiddleware:
    """An aiohttp client middleware that answers a 401 with one site's login (see the module
    doc). One per download: it remembers the scheme the server chose."""

    def __init__(self, login: SiteLogin) -> None:
        self.site = login.site
        self._digest = aiohttp.DigestAuthMiddleware(login.username, login.password)
        self._basic = aiohttp.encode_basic_auth(login.username, login.password)
        self._use_basic = False

    async def __call__(
        self, request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
    ) -> aiohttp.ClientResponse:
        if self._use_basic:
            request.headers[hdrs.AUTHORIZATION] = self._basic
            return await handler(request)
        response = await self._digest(request, handler)  # answers a Digest challenge itself
        offered = schemes(challenges(response)) if response.status == 401 else set()
        if "basic" in offered and "digest" not in offered:
            self._use_basic = True  # the server asked for Basic: now (and later) it gets it
            response.release()
            request.headers[hdrs.AUTHORIZATION] = self._basic
            return await handler(request)
        return response
