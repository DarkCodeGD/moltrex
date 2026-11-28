# SPDX-License-Identifier: GPL-3.0-or-later
"""Which route the proxy settings ask for, and that a Route never shows its password."""

from __future__ import annotations

import pytest
from aiohttp_socks import ProxyConnector
from yarl import URL

from moltrex.backends.http.proxy import Route, route_for
from moltrex.core.settings import ProxySettings


def settings(mode: str, url: str = "") -> ProxySettings:
    return ProxySettings(mode=mode, url=url)


@pytest.mark.parametrize(
    ("mode", "url", "system", "expected"),
    [
        ("none", "socks5://p:1080", "http://sys:3128", Route()),
        ("manual", "socks5h://p:1080", None, Route("socks", "socks5h://p:1080")),
        ("manual", "http://u:pw@p:3128", None, Route("http", "http://u:pw@p:3128")),
        ("manual", "https://p:8443", None, Route("http", "https://p:8443")),
        ("manual", "", "http://sys:3128", Route()),  # manual with no URL: direct, not system
        ("manual", "ftp://p:21", None, Route()),
        ("manual", "not a url at all", None, Route()),
        ("system", "socks5://ignored:1", "http://sys:3128", Route("http", "http://sys:3128")),
        ("system", "", None, Route()),
    ],
)
def test_route_for(mode: str, url: str, system: str | None, expected: Route) -> None:
    assert route_for(settings(mode, url), lambda: system) == expected


def test_a_route_never_shows_its_password() -> None:
    route = Route("socks", "socks5h://bob:hunter2@p:1080")
    assert "hunter2" not in repr(route) and "hunter2" not in route.label
    assert "bob" in route.label  # which account is still useful in a log
    assert Route().label == "direct"


def test_only_http_routes_set_a_request_proxy() -> None:
    assert Route("http", "http://u:pw@p:3128").proxy == URL("http://u:pw@p:3128")
    assert Route("socks", "socks5://p:1080").proxy is None
    assert Route().proxy is None


@pytest.mark.parametrize(
    ("scheme", "rdns"), [("socks5h", True), ("socks5", False), ("socks4", False)]
)
async def test_socks_connectors_resolve_where_the_scheme_says(scheme: str, rdns: bool) -> None:
    connector = Route("socks", f"{scheme}://u:pw@p:1080").connector(resolver=None)
    try:
        assert isinstance(connector, ProxyConnector)
        assert connector._rdns is rdns  # pyright: ignore[reportPrivateUsage]
        assert connector.limit == 0  # the HostLimiter decides, not aiohttp
    finally:
        await connector.close()
