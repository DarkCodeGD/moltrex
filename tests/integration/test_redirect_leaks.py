# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden rule 4 on the wire: logins only ever reach the hosts the browser would send them to.

Every test plants secrets, follows a realistic redirect chain, then asks the SERVER which hosts
actually received them. That's the only view that counts.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.core.downloader import DownloadError, DownloadTask
from moltrex.core.job import BrowserCookie, RequestInfo
from moltrex.core.limits import HostLimiter
from tests.fakes import RecordingEvents
from tests.integration.server import FakeDns, MisbehavingServer

DATA = os.urandom(512 * 1024)
GH_SESSION = BrowserCookie("user_session", "gh-secret-session-value", "github.test")
GH_DOMAIN = BrowserCookie("logged_in", "gh-domain-cookie", ".github.test", host_only=False)
CDN_TOKEN = BrowserCookie("cdn_auth", "cdn-secret-token", "cdn.test")
SECURE_ONLY = BrowserCookie("secure_sid", "only-over-https", "github.test", secure=True)
TOKEN = "Bearer ghp_TOPSECRETTOKEN"


@pytest.fixture
async def engine() -> AsyncIterator[HttpDownloader]:
    dl = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), min_split=64 * 1024)
    yield dl
    await dl.aclose()


def task(
    url: str,
    folder: Path,
    *,
    cookies: tuple[BrowserCookie, ...] = (),
    headers: tuple[tuple[str, str], ...] = (),
    referrer: str | None = None,
) -> DownloadTask:
    request = RequestInfo(referrer=referrer, user_agent="Mozilla/5.0 (test)", headers=headers)
    return DownloadTask("leaktest01", url, folder, None, request, None, cookies=cookies)


def redirect(server: MisbehavingServer, host: str, to: str) -> str:
    return server.url(host, f"/r?to={quote(to, safe='')}")


def secrets_seen_by(server: MisbehavingServer, host: str) -> set[str]:
    """Which planted secrets reached `host`, in any header."""
    planted = [
        GH_SESSION.value,
        GH_DOMAIN.value,
        CDN_TOKEN.value,
        SECURE_ONLY.value,
        "TOPSECRETTOKEN",
        "s3cr3t-pass",
        "page-token-123",
    ]
    found: set[str] = set()
    for seen in server.seen_by(host):
        blob = " ".join(f"{k}: {v}" for k, v in seen.headers.items()) + " " + seen.path_qs
        found.update(p for p in planted if p in blob)
    return found


async def test_github_to_cdn_chain_keeps_each_hosts_secrets_at_home(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    final = server.url("cdn.test", server.add("release.tar.gz", DATA))
    start = redirect(server, "github.test", final)
    result = await engine.download(
        task(
            start,
            tmp_path,
            cookies=(GH_SESSION, GH_DOMAIN, CDN_TOKEN),
            headers=(("Authorization", TOKEN),),
        ),
        RecordingEvents(),
    )
    assert result.path.read_bytes() == DATA
    assert secrets_seen_by(server, "github.test") == {
        GH_SESSION.value,
        GH_DOMAIN.value,
        "TOPSECRETTOKEN",
    }
    assert secrets_seen_by(server, "cdn.test") == {CDN_TOKEN.value}  # its own cookie, nothing else


async def test_every_connection_to_the_cdn_gets_its_cookie_and_nothing_more(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """Multi-connection: the helpers talk to the CDN directly, with the same scoping."""
    final = server.url(
        "cdn.test", server.add("big.bin", DATA * 4) + "?need_cookie=cdn_auth=cdn-secret-token"
    )
    await engine.download(
        task(
            redirect(server, "github.test", final),
            tmp_path,
            cookies=(GH_SESSION, CDN_TOKEN),
            headers=(("Authorization", TOKEN),),
        ),
        RecordingEvents(),
    )
    cdn = server.requests_for("big.bin")
    assert len(cdn) > 1 and all(CDN_TOKEN.value in (s.header("Cookie") or "") for s in cdn)
    assert secrets_seen_by(server, "cdn.test") == {CDN_TOKEN.value}


async def test_domain_cookies_reach_subdomains_but_host_only_cookies_dont(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    final = server.url("objects.github.test", server.add("asset.zip", DATA))
    await engine.download(
        task(redirect(server, "github.test", final), tmp_path, cookies=(GH_SESSION, GH_DOMAIN)),
        RecordingEvents(),
    )
    assert secrets_seen_by(server, "objects.github.test") == {GH_DOMAIN.value}


async def test_credentials_are_never_resent_to_another_origin_even_on_the_same_host(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """Origin = scheme + host + PORT. A different port is a different site."""
    other_port = server.url("github.test", "").replace(f":{server.port}", ":1")
    with pytest.raises(DownloadError):  # nothing listens on port 1; what matters is the request
        await engine.download(
            task(
                redirect(server, "github.test", other_port + "/f/x"),
                tmp_path,
                headers=(("Authorization", TOKEN), ("X-Api-Key", "TOPSECRETTOKEN")),
            ),
            RecordingEvents(),
        )
    assert secrets_seen_by(server, "github.test") == {"TOPSECRETTOKEN"}  # only the first hop


async def test_secure_cookies_never_travel_over_plain_http(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("github.test", server.add("s.bin", DATA))
    await engine.download(task(url, tmp_path, cookies=(SECURE_ONLY, GH_SESSION)), RecordingEvents())
    assert secrets_seen_by(server, "github.test") == {GH_SESSION.value}


async def test_url_passwords_become_an_origin_bound_credential(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    final = server.url("cdn.test", server.add("p.bin", DATA))
    path = "/r?to=" + quote(final, safe="")
    start = f"http://alice:s3cr3t-pass@files.test:{server.port}{path}&need_auth=alice:s3cr3t-pass"
    server.add("guarded.bin", DATA)
    guarded = f"http://alice:s3cr3t-pass@files.test:{server.port}/f/guarded.bin?need_auth=alice:s3cr3t-pass"
    result = await engine.download(task(guarded, tmp_path), RecordingEvents())
    assert result.path.read_bytes() == DATA  # the password worked on its own origin
    await engine.download(task(start, tmp_path), RecordingEvents())
    assert "s3cr3t-pass" not in " ".join(s.path_qs for s in server.seen if s.host == "cdn.test")
    cdn_auth = [s.header("Authorization") for s in server.seen_by("cdn.test")]
    assert cdn_auth and all(a is None for a in cdn_auth)


async def test_referer_follows_strict_origin_when_cross_origin(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    page = f"http://github.test:{server.port}/owner/repo/releases?page-token-123#frag"
    final = server.url("cdn.test", server.add("r.bin", DATA))
    await engine.download(
        task(redirect(server, "github.test", final), tmp_path, referrer=page), RecordingEvents()
    )
    first = server.seen_by("github.test")[0].header("Referer")
    assert first == page.split("#")[0]  # same origin: the full page, minus the fragment
    assert {s.header("Referer") for s in server.seen_by("cdn.test")} == {
        f"http://github.test:{server.port}/"  # other origin: just where we came from
    }


async def test_cookies_set_during_the_chain_stay_on_their_host(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """github sets a cookie on the way through, then redirects to a file on itself that needs
    it, then on to the CDN. The CDN must not get it."""
    final = server.url("cdn.test", server.add("c.bin", DATA))
    gated = server.url("github.test", "/r?to=" + quote(final, safe=""))
    start = server.url(
        "github.test", "/set-cookie?gh_flow=page-token-123&next=" + quote(gated, safe="")
    )
    await engine.download(task(start, tmp_path), RecordingEvents())
    assert "page-token-123" in (server.seen_by("github.test")[-1].header("Cookie") or "")
    assert secrets_seen_by(server, "cdn.test") == set()


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/loop", "redirect_loop"),
        ("/status/302", "bad_redirect"),
        ("/r?to=" + quote("file:///etc/passwd", safe=""), "bad_redirect"),
    ],
)
async def test_broken_redirects_fail_plainly(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path, path: str, kind: str
) -> None:
    with pytest.raises(DownloadError) as info:
        await engine.download(task(server.url("x.test", path), tmp_path), RecordingEvents())
    assert info.value.error.kind == kind and not info.value.retryable


async def test_raw_cookie_headers_from_the_browser_are_never_forwarded(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    final = server.url("cdn.test", server.add("h.bin", DATA))
    await engine.download(
        task(
            redirect(server, "github.test", final),
            tmp_path,
            headers=(("Cookie", f"user_session={GH_SESSION.value}"),),
        ),
        RecordingEvents(),
    )
    assert secrets_seen_by(server, "github.test") == set() == secrets_seen_by(server, "cdn.test")


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


async def test_nothing_secret_reaches_the_logs(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    final = server.url("cdn.test", server.add("l.bin", DATA) + "?drop=100000&drop_times=2")
    capture, root = _Capture(), logging.getLogger()
    old_level = root.level
    root.addHandler(capture)
    root.setLevel(logging.DEBUG)
    try:
        await engine.download(
            task(
                redirect(server, "github.test", final),
                tmp_path,
                cookies=(GH_SESSION, CDN_TOKEN),
                headers=(("Authorization", TOKEN),),
            ),
            RecordingEvents(),
        )
    finally:
        root.removeHandler(capture)
        root.setLevel(old_level)
    text = "\n".join(capture.lines)
    assert text  # the engine did log (drops, reconnects); otherwise this test proves nothing
    for secret in (GH_SESSION.value, CDN_TOKEN.value, "TOPSECRETTOKEN"):
        assert secret not in text
    assert "gh-secret" not in repr(GH_SESSION)
