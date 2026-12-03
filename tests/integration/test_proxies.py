# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads through real (tiny) SOCKS and HTTP proxies, checked from the proxy's side."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.core.downloader import DownloadError, DownloadTask
from moltrex.core.job import RequestInfo
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import Settings, with_changes
from tests.fakes import RecordingEvents
from tests.integration.proxies import HttpProxy, SocksProxy, closed_port
from tests.integration.server import FakeDns, MisbehavingServer

MiB = 1024 * 1024
DATA = os.urandom(2 * MiB)


class System:
    """What the desktop says the proxy is (Phase 2 detects it for real)."""

    proxy: str | None = None


@pytest.fixture
def system() -> System:
    return System()


@pytest.fixture
async def engine(system: System) -> AsyncIterator[HttpDownloader]:
    dl = HttpDownloader(
        limiter=HostLimiter(16),
        resolver=FakeDns(),
        min_split=64 * 1024,
        reconnect_delay=0.01,
        system_proxy=lambda _url: system.proxy,
    )
    yield dl
    await dl.aclose()


@pytest.fixture
async def socks() -> AsyncIterator[SocksProxy]:
    proxy = SocksProxy()
    await proxy.start()
    yield proxy
    await proxy.close()


def use(engine: HttpDownloader, mode: str, url: str = "", *, per_download: int = 4) -> None:
    engine.configure(
        with_changes(
            Settings(),
            {"proxy": {"mode": mode, "url": url}, "connections": {"per_download": per_download}},
        )
    )


def task(url: str, folder: Path, job_id: str = "proxytest") -> DownloadTask:
    folder.mkdir(parents=True, exist_ok=True)
    return DownloadTask(job_id, url, folder, None, RequestInfo(), None)


async def test_socks5h_carries_every_byte_and_looks_names_up_at_the_proxy(
    engine: HttpDownloader, server: MisbehavingServer, socks: SocksProxy, tmp_path: Path
) -> None:
    use(engine, "manual", socks.url("socks5h"))
    result = await engine.download(
        task(server.url("cdn.test", server.add("a.bin", DATA)), tmp_path), RecordingEvents()
    )
    assert result.path.read_bytes() == DATA
    assert len(socks.tunnels) > 1  # the extra connections went through it too
    assert all(t.dest == "cdn.test" and t.by_name for t in socks.tunnels)  # no local DNS
    assert socks.downstream >= len(DATA)


async def test_socks5_looks_names_up_locally(
    engine: HttpDownloader, server: MisbehavingServer, socks: SocksProxy, tmp_path: Path
) -> None:
    """curl's meaning: socks5:// resolves here, socks5h:// at the proxy."""
    use(engine, "manual", socks.url("socks5"), per_download=1)
    url = server.url("localhost", server.add("b.bin", DATA))
    assert (await engine.download(task(url, tmp_path), RecordingEvents())).path.read_bytes() == DATA
    assert socks.tunnels and not any(t.by_name for t in socks.tunnels)  # it was sent an IP


async def test_socks4_works(
    engine: HttpDownloader, server: MisbehavingServer, socks: SocksProxy, tmp_path: Path
) -> None:
    use(engine, "manual", socks.url("socks4"), per_download=1)
    url = server.url("localhost", server.add("c.bin", DATA))
    assert (await engine.download(task(url, tmp_path), RecordingEvents())).path.read_bytes() == DATA
    assert socks.tunnels


async def test_socks_passwords_work_and_a_wrong_one_fails_without_retrying(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    proxy = SocksProxy(user="bob", password="hunter2")
    await proxy.start()
    try:
        url = server.url("cdn.test", server.add("d.bin", DATA))
        use(engine, "manual", proxy.url("socks5h", user="bob", password="hunter2"))
        assert (
            await engine.download(task(url, tmp_path), RecordingEvents())
        ).path.read_bytes() == DATA
        assert {t.user for t in proxy.tunnels} == {"bob"}

        use(engine, "manual", proxy.url("socks5h", user="bob", password="wrong"))
        with pytest.raises(DownloadError) as info:
            await engine.download(task(url, tmp_path / "again"), RecordingEvents())
        assert info.value.error.kind == "proxy_refused" and not info.value.retryable
        assert proxy.refused == 1  # no reconnect storm against a proxy that said no
    finally:
        await proxy.close()


async def test_http_proxy_password_reaches_only_the_proxy(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    proxy = HttpProxy(user="bob", password="hunter2")
    await proxy.start()
    try:
        use(engine, "manual", proxy.url("http", user="bob", password="hunter2"))
        final = server.url("cdn.test", server.add("e.bin", DATA))
        url = server.url("github.test", "/r?to=" + final)
        assert (
            await engine.download(task(url, tmp_path), RecordingEvents())
        ).path.read_bytes() == DATA
        assert {t.dest for t in proxy.tunnels} == {"github.test", "cdn.test"}
        assert len(proxy.tunnels) > 2  # probe hop, redirect target, and the extra connections
        assert all("Proxy-Authorization" in h for h in proxy.headers_seen)
        assert all(s.header("Proxy-Authorization") is None for s in server.seen)
        assert proxy.downstream >= len(DATA)
    finally:
        await proxy.close()


async def test_a_wrong_http_proxy_password_fails_plainly(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    proxy = HttpProxy(user="bob", password="hunter2")
    await proxy.start()
    try:
        use(engine, "manual", proxy.url("http", user="bob", password="nope"))
        with pytest.raises(DownloadError) as info:
            await engine.download(
                task(server.url("cdn.test", server.add("f.bin", DATA)), tmp_path), RecordingEvents()
            )
        assert info.value.error.kind == "proxy_refused" and not info.value.retryable
        assert not server.seen
    finally:
        await proxy.close()


@pytest.mark.parametrize("scheme", ["socks5h", "http"])
async def test_an_unreachable_proxy_says_so_and_is_worth_retrying(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path, scheme: str
) -> None:
    use(engine, "manual", f"{scheme}://127.0.0.1:{closed_port()}")
    with pytest.raises(DownloadError) as info:
        await engine.download(
            task(server.url("cdn.test", server.add("g.bin", DATA)), tmp_path), RecordingEvents()
        )
    assert info.value.error.kind == "proxy" and info.value.retryable
    assert "proxy" in info.value.error.message
    assert not server.seen  # never went around the proxy


async def test_mode_none_ignores_the_url_and_system_follows_the_desktop(
    engine: HttpDownloader,
    server: MisbehavingServer,
    socks: SocksProxy,
    system: System,
    tmp_path: Path,
) -> None:
    url = server.url("cdn.test", server.add("h.bin", DATA))
    use(engine, "none", socks.url("socks5h"))
    await engine.download(task(url, tmp_path / "1"), RecordingEvents())
    assert not socks.tunnels

    use(engine, "system")  # the desktop says: no proxy
    await engine.download(task(url, tmp_path / "2"), RecordingEvents())
    assert not socks.tunnels

    system.proxy = socks.url("socks5h")  # the desktop says: this proxy
    await engine.download(task(url, tmp_path / "3"), RecordingEvents())
    assert socks.tunnels


async def test_changing_the_proxy_leaves_running_downloads_alone(
    engine: HttpDownloader, server: MisbehavingServer, socks: SocksProxy, tmp_path: Path
) -> None:
    """New downloads take the new proxy; the running one finishes on its own, and its old
    connection pool closes once it's done."""
    second = SocksProxy()
    await second.start()
    try:
        use(engine, "manual", socks.url("socks5h"))
        slow = server.url("a.test", server.add("slow.bin", DATA) + "?bps=4000000")
        running = asyncio.create_task(
            engine.download(task(slow, tmp_path / "1", "job-a"), RecordingEvents())
        )
        await socks.relayed.wait()

        use(engine, "manual", second.url("socks5h"))
        quick = server.url("b.test", server.add("quick.bin", DATA))
        assert (
            await engine.download(task(quick, tmp_path / "2", "job-b"), RecordingEvents())
        ).path.read_bytes() == DATA
        assert (await running).path.read_bytes() == DATA

        assert {t.dest for t in socks.tunnels} == {"a.test"}
        assert {t.dest for t in second.tunnels} == {"b.test"}
        assert list(engine._pools) == [engine.route(quick)]  # pyright: ignore[reportPrivateUsage]
    finally:
        await second.close()


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


async def test_the_proxy_password_never_reaches_the_logs(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    proxy = SocksProxy(user="bob", password="hunter2")
    await proxy.start()
    capture, root = _Capture(), logging.getLogger()
    old = root.level
    root.addHandler(capture)
    root.setLevel(logging.DEBUG)
    try:
        use(engine, "manual", proxy.url("socks5h", user="bob", password="hunter2"))
        await engine.download(
            task(server.url("cdn.test", server.add("l.bin", DATA)), tmp_path), RecordingEvents()
        )
    finally:
        root.removeHandler(capture)
        root.setLevel(old)
        await proxy.close()
    text = "\n".join(capture.lines)
    assert "connecting via socks5h://bob:" in text  # it was logged, just without the password
    assert "hunter2" not in text
    assert "hunter2" not in repr(engine.route("http://cdn.test/l.bin"))
