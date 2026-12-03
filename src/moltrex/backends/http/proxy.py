# SPDX-License-Identifier: GPL-3.0-or-later
"""How connections reach the internet: directly, through an HTTP(S) proxy, or through SOCKS.

* **HTTP(S) proxies** use aiohttp's own proxy support: plain-http downloads are sent to the
  proxy as absolute-URL requests, https ones through a CONNECT tunnel. (Tunnelling everything
  through CONNECT would be simpler, but common proxies such as squid only allow CONNECT to
  port 443, so plain-http downloads would break.) Credentials in the proxy URL become a
  `Proxy-Authorization` header that only the proxy sees.
* **SOCKS** goes through aiohttp-socks, with curl's meaning for each scheme: `socks5h://` lets
  the proxy look up host names (nothing about where you're going leaks to the local DNS),
  `socks5://` and `socks4://` look them up locally.
* `mode = "system"` asks `system_proxy(url)` for the download's address: the app wires it to
  the desktop's setting (platform/proxy.py, D49), which may send some addresses direct.
  aiohttp's own reading of the environment stays off (`trust_env`): only that hook decides,
  because a proxy you didn't choose is worse than none.

A `Route` holds the proxy password in memory. Its `repr` and `label` never show it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp_socks import ProxyConnectionError, ProxyConnector, ProxyTimeoutError, ProxyType
from yarl import URL

from moltrex.core.redact import redact_url
from moltrex.core.settings import ProxySettings

# The proxy couldn't be reached: worth retrying, like any dropped connection.
PROXY_TRANSIENT = (ProxyConnectionError, ProxyTimeoutError)

_SOCKS = {
    "socks5h": (ProxyType.SOCKS5, True),  # (type, remote DNS)
    "socks5": (ProxyType.SOCKS5, False),
    "socks4": (ProxyType.SOCKS4, False),
}


@dataclass(frozen=True, slots=True)
class Route:
    kind: Literal["direct", "http", "socks"] = "direct"
    url: str = field(default="", repr=False)  # the full proxy URL, password included

    @property
    def label(self) -> str:
        """For logs and the UI: the proxy without its password."""
        return "direct" if self.kind == "direct" else redact_url(self.url)

    def __repr__(self) -> str:
        return f"Route({self.label})"

    def connector(self, *, resolver: AbstractResolver | None) -> aiohttp.TCPConnector:
        """A fresh connection pool for this route. limit=0: the HostLimiter decides."""
        if self.kind != "socks":
            return aiohttp.TCPConnector(resolver=resolver, limit=0)
        url = URL(self.url)
        proxy_type, rdns = _SOCKS[url.scheme]
        # aiohttp-socks brings its own name lookup (`resolver` doesn't apply): remote with
        # socks5h, the system's otherwise.
        return ProxyConnector(
            host=url.host or "",
            port=url.port or 1080,
            proxy_type=proxy_type,
            username=url.user,
            password=url.password,
            rdns=rdns,
            limit=0,
        )

    @property
    def proxy(self) -> URL | None:
        """The HTTP(S) proxy for `session.get(proxy=)`, or None. Its password stays in the URL:
        aiohttp turns it into `Proxy-Authorization` on the proxy hop only (the request to the
        proxy for http, the CONNECT for https), never inside the tunnel to the website.
        (`proxy_headers` would be the non-deprecated alternative, but aiohttp ignores it for
        plain-http requests, so the proxy would see no credentials.)"""
        return URL(self.url) if self.kind == "http" else None


#: The desktop's proxy for a download from this URL, or None to connect directly.
SystemProxy = Callable[[str], str | None]


def route_for(settings: ProxySettings, system_proxy: SystemProxy, target: str) -> Route:
    """The route the settings ask for, for a download from `target`. An empty or unusable
    proxy URL means a direct connection."""
    if settings.mode == "none":
        return Route()
    raw = settings.url if settings.mode == "manual" else (system_proxy(target) or "")
    try:
        url = URL(raw.strip())
    except ValueError:
        return Route()
    if not url.host:
        return Route()
    if url.scheme in _SOCKS:
        return Route("socks", str(url))
    if url.scheme in ("http", "https"):
        return Route("http", str(url))
    return Route()
