# SPDX-License-Identifier: GPL-3.0-or-later
"""The test server misbehaves exactly as documented. (Test the tester before trusting it.)"""

from __future__ import annotations

import gzip

import aiohttp
import pytest

from tests.integration.server import FakeDns, MisbehavingServer

DATA = bytes(range(256)) * 400  # 100 KiB


async def test_ranges_like_a_good_server(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    path = server.add("a.bin", DATA)
    url = server.url("cdn.test", path)
    async with client.get(url) as r:
        assert r.status == 200 and r.headers["Accept-Ranges"] == "bytes"
        assert r.content_length == len(DATA) and await r.read() == DATA
    for header, expect in (
        ("bytes=100-199", DATA[100:200]),
        ("bytes=102300-", DATA[102300:]),
        ("bytes=-50", DATA[-50:]),
        ("bytes=102000-999999", DATA[102000:]),
    ):
        async with client.get(url, headers={"Range": header}) as r:
            assert r.status == 206, header
            assert await r.read() == expect, header
            assert r.headers["Content-Range"].endswith(f"/{len(DATA)}")
    async with client.get(url, headers={"Range": f"bytes={len(DATA)}-"}) as r:
        assert r.status == 416 and r.headers["Content-Range"] == f"bytes */{len(DATA)}"


async def test_norange_ignores_range(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    url = server.url("old.test", server.add("a.bin", DATA) + "?norange=1")
    async with client.get(url, headers={"Range": "bytes=10-"}) as r:
        assert r.status == 200 and "Accept-Ranges" not in r.headers and await r.read() == DATA


async def test_drop_cuts_the_body_and_drop_times_limits_it(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    url = server.url("flaky.test", server.add("a.bin", DATA) + "?drop=5000&drop_times=1")
    async with client.get(url) as r:
        with pytest.raises(aiohttp.ClientPayloadError):
            await r.read()
    async with client.get(url) as r:  # second request: the network "recovered"
        assert await r.read() == DATA


async def test_lie_claims_more_than_it_sends(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    url = server.url("liar.test", server.add("a.bin", DATA) + "?lie=1000")
    async with client.get(url) as r:
        assert r.content_length == len(DATA) + 1000
        with pytest.raises(aiohttp.ClientPayloadError):
            await r.read()


async def test_nolength_and_gzip(server: MisbehavingServer, client: aiohttp.ClientSession) -> None:
    path = server.add("a.bin", DATA)
    async with client.get(server.url("x.test", path + "?nolength=1")) as r:
        assert r.content_length is None and await r.read() == DATA
    async with client.get(server.url("x.test", path + "?gzip=1")) as r:
        assert r.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(await r.read()) == DATA


async def test_redirects_across_hosts_and_records_requests(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    final = server.url("cdn.test", server.add("a.bin", DATA))
    hop = server.url("github.test", f"/r?to={final}&code=301")
    async with client.get(hop) as r:
        assert await r.read() == DATA
    assert [s.host for s in server.seen] == ["github.test", "cdn.test"]


async def test_cookie_and_auth_gates(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    path = server.add("a.bin", DATA)
    async with client.get(server.url("x.test", path + "?need_cookie=sid=1")) as r:
        assert r.status == 403
    async with client.get(
        server.url("x.test", path + "?need_cookie=sid=1"), headers={"Cookie": "sid=1"}
    ) as r:
        assert r.status == 200
    async with client.get(server.url("x.test", path + "?need_auth=u:p")) as r:
        assert r.status == 401 and r.headers["WWW-Authenticate"].startswith("Basic")
    auth = {"Authorization": aiohttp.encode_basic_auth("u", "p")}
    async with client.get(server.url("x.test", path + "?need_auth=u:p"), headers=auth) as r:
        assert r.status == 200


async def test_throttle_slows_it_down(
    server: MisbehavingServer, client: aiohttp.ClientSession
) -> None:
    import time

    url = server.url("slow.test", server.add("a.bin", DATA[: 64 * 1024]) + "?bps=320000")
    t0 = time.monotonic()
    async with client.get(url) as r:
        await r.read()
    assert time.monotonic() - t0 >= 0.15  # 64 KiB at ~312 KiB/s is ~0.2 s


async def test_fake_dns_never_resolves_real_names() -> None:
    with pytest.raises(OSError, match="tests stay offline"):
        await FakeDns().resolve("github.com")
