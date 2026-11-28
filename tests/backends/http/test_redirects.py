# SPDX-License-Identifier: GPL-3.0-or-later
"""The pure parts of the leak rules: origins, credentials, Referer policy, cookie parsing."""

from __future__ import annotations

import pytest
from yarl import URL

from moltrex.backends.http.redirects import (
    cookie_jar,
    cookies_from_header,
    origin,
    referrer_for,
    split_credentials,
)
from moltrex.core.job import BrowserCookie, RequestInfo


def test_origin_includes_scheme_host_and_port() -> None:
    assert origin(URL("https://GitHub.com/x")) == origin(URL("https://github.com:443/y"))
    assert origin(URL("https://github.com/")) != origin(URL("http://github.com/"))
    assert origin(URL("https://github.com/")) != origin(URL("https://github.com:8443/"))


def test_split_credentials_takes_sensitive_headers_and_url_passwords() -> None:
    request = RequestInfo(headers=(("Authorization", "Bearer t"), ("X-Api-Key", "k"),
                                   ("Cookie", "a=b"), ("Accept-Language", "en")))  # fmt: skip
    url, creds = split_credentials(URL("https://u:p@host.test/f"), request)
    assert url == URL("https://host.test/f")
    assert creds == {"Authorization": "Basic dTpw", "X-Api-Key": "k"}  # Cookie: jar only


@pytest.mark.parametrize(
    ("referrer", "target", "expected"),
    [
        ("https://a.test/page?x=1#f", "https://a.test/file", "https://a.test/page?x=1"),
        ("https://a.test/page?token=1", "https://b.test/file", "https://a.test/"),
        ("https://a.test/page", "http://a.test/file", None),
        ("https://user:pw@a.test/p", "https://a.test/f", "https://a.test/p"),
        ("javascript:alert(1)", "https://a.test/f", None),
        (None, "https://a.test/f", None),
    ],
)
def test_referrer_policy(referrer: str | None, target: str, expected: str | None) -> None:
    assert referrer_for(referrer, URL(target)) == expected


async def test_cookies_without_a_domain_never_become_shared() -> None:
    """aiohttp sends 'shared' cookies to EVERY host; ours are always pinned."""
    jar = cookie_jar(
        [BrowserCookie("a", "1", "one.test"), BrowserCookie("b", "2", ".two.test", host_only=False)]
    )
    assert set(jar.filter_cookies(URL("https://one.test/"))) == {"a"}
    assert set(jar.filter_cookies(URL("https://x.two.test/"))) == {"b"}
    assert set(jar.filter_cookies(URL("https://evil.test/"))) == set()
    assert set(jar.filter_cookies(URL("https://sub.one.test/"))) == set()  # host-only


async def test_cookie_paths_are_respected() -> None:
    jar = cookie_jar([BrowserCookie("p", "1", "a.test", path="/private")])
    assert set(jar.filter_cookies(URL("https://a.test/private/f"))) == {"p"}
    assert set(jar.filter_cookies(URL("https://a.test/public/f"))) == set()


def test_raw_cookie_headers_become_host_only_cookies() -> None:
    cookies = cookies_from_header("a=1; b=two=2;bad; =x", "https://dl.test/file")
    assert [(c.name, c.value, c.domain, c.host_only) for c in cookies] == [
        ("a", "1", "dl.test", True),
        ("b", "two=2", "dl.test", True),
    ]
