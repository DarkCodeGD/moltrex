# SPDX-License-Identifier: GPL-3.0-or-later
"""Sites that want a username and password (HTTP 401; D33).

The engine says so with a LoginRequiredError (the core asks the user). Given the user's login,
it answers the site's challenge: Digest whenever offered (the password never crosses the wire),
Basic only when that's what was asked for, and never at all to any other site.
"""

from __future__ import annotations

import base64
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.core.downloader import DownloadTask, LoginRequiredError
from moltrex.core.failures import ErrorKind
from moltrex.core.job import RequestInfo, SiteLogin
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import Settings, with_changes
from tests.fakes import RecordingEvents
from tests.integration.server import FakeDns, MisbehavingServer, Seen

MiB = 1024 * 1024
DATA = os.urandom(2 * MiB)
PASSWORD = "correct horse battery staple"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "Downloads"
    path.mkdir()
    return path


@pytest.fixture
async def engine() -> AsyncIterator[HttpDownloader]:
    dl = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), min_split=64 * 1024)
    dl.configure(with_changes(Settings(), {"connections": {"per_download": 4}}))
    yield dl
    await dl.aclose()


def task(url: str, folder: Path, login: SiteLogin | None = None) -> DownloadTask:
    return DownloadTask("login12345", url, folder, None, RequestInfo(), None, login=login)


def site(server: MisbehavingServer, host: str = "files.test") -> str:
    return f"http://{host}:{server.port}"


def secret_seen(requests: list[Seen]) -> bool:
    """Did the password cross the wire in any form a server could read back?"""
    encoded = base64.b64encode(f"me:{PASSWORD}".encode()).decode()
    return any(
        PASSWORD in value or encoded in value for s in requests for value in s.headers.values()
    )


async def test_a_site_that_wants_a_login_says_so(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    url = server.url("files.test", server.add("a.bin", DATA) + f"?need_auth=me:{PASSWORD}")
    with pytest.raises(LoginRequiredError) as info:
        await engine.download(task(url, folder), RecordingEvents())
    error = info.value
    assert error.site == site(server) and error.realm == "files" and not error.rejected
    assert error.error.kind is ErrorKind.NEEDS_PASSWORD and not error.retryable
    assert "offers: basic" in error.error.detail
    assert not list(folder.iterdir())


async def test_basic_is_sent_only_after_the_site_asks_then_up_front(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    url = server.url("files.test", server.add("b.bin", DATA) + f"?need_auth=me:{PASSWORD}")
    login = SiteLogin(site(server), "me", PASSWORD)
    result = await engine.download(task(url, folder, login), RecordingEvents())
    assert result.path.read_bytes() == DATA
    asked = server.requests_for("b.bin")
    assert asked[0].header("Authorization") is None  # nothing before the site asked
    assert all((s.header("Authorization") or "").startswith("Basic ") for s in asked[1:])
    assert len(asked) > 2  # the other connections answered up front: one 401 in total


async def test_digest_never_sends_the_password(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    url = server.url("files.test", server.add("d.bin", DATA) + f"?need_digest=me:{PASSWORD}")
    login = SiteLogin(site(server), "me", PASSWORD)
    result = await engine.download(task(url, folder, login), RecordingEvents())
    assert result.path.read_bytes() == DATA
    asked = server.requests_for("d.bin")
    assert all((s.header("Authorization") or "").startswith("Digest ") for s in asked[1:])
    assert not secret_seen(server.seen)


async def test_digest_is_chosen_when_basic_would_also_do(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    query = f"?need_digest=me:{PASSWORD}&also_basic=1"
    url = server.url("files.test", server.add("e.bin", DATA) + query)
    login = SiteLogin(site(server), "me", PASSWORD)
    result = await engine.download(task(url, folder, login), RecordingEvents())
    assert result.path.read_bytes() == DATA
    assert not secret_seen(server.seen)


@pytest.mark.parametrize("mode", ["need_auth", "need_digest"])
async def test_a_wrong_password_is_reported_as_rejected(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path, mode: str
) -> None:
    url = server.url("files.test", server.add("w.bin", DATA) + f"?{mode}=me:{PASSWORD}")
    login = SiteLogin(site(server), "me", "wrong")
    with pytest.raises(LoginRequiredError) as info:
        await engine.download(task(url, folder, login), RecordingEvents())
    assert info.value.rejected and info.value.site == site(server)


async def test_a_login_never_reaches_another_site(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    """files.test wants a login, then redirects to a CDN: the CDN sees no Authorization."""
    final = server.url("cdn.test", server.add("r.bin", DATA))
    url = server.url("files.test", f"/r?need_auth=me:{PASSWORD}&to={final}")
    login = SiteLogin(site(server), "me", PASSWORD)
    result = await engine.download(task(url, folder, login), RecordingEvents())
    assert result.path.read_bytes() == DATA
    assert any(s.header("Authorization") for s in server.seen_by("files.test"))
    assert not any(s.header("Authorization") for s in server.seen_by("cdn.test"))


async def test_a_login_for_another_site_is_not_offered_here(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    url = server.url("files.test", server.add("o.bin", DATA) + f"?need_auth=me:{PASSWORD}")
    login = SiteLogin(site(server, "elsewhere.test"), "me", PASSWORD)
    with pytest.raises(LoginRequiredError) as info:
        await engine.download(task(url, folder, login), RecordingEvents())
    assert not info.value.rejected  # we never sent it: this site's login is still unknown
    assert not secret_seen(server.seen)


async def test_a_refused_digest_login_never_falls_back_to_basic(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    """The server offers both; our Digest answer is refused. Retrying with Basic would hand the
    (mistyped, but probably close) password over in plain base64."""
    query = f"?need_digest=me:{PASSWORD}&also_basic=1"
    url = server.url("files.test", server.add("f.bin", DATA) + query)
    login = SiteLogin(site(server), "me", "correct horse battery stapel")
    with pytest.raises(LoginRequiredError) as info:
        await engine.download(task(url, folder, login), RecordingEvents())
    assert info.value.rejected
    assert not any((s.header("Authorization") or "").startswith("Basic") for s in server.seen)
