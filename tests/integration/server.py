# SPDX-License-Identifier: GPL-3.0-or-later
"""A local HTTP server that misbehaves on request, so the engine is tested against every way
real servers go wrong, with no internet involved.

It answers for any `*.test` hostname (`github.test`, `cdn.test`, ...). `FakeDns` sends them
all to 127.0.0.1, and the server tells them apart by the Host header, so cross-host redirects
and cookie domains behave exactly as they would between real websites.

Files are served from `server.files` at `/f/<name>`. Query parameters pick the misbehaviour:

    norange=1     ignore Range and always send the whole file with 200 (old servers, some CDNs)
    bps=N         throttle to about N bytes per second
    chunk=N       write the body N bytes at a time (default 16 KiB; bigger = faster server)
    drop=N        cut the connection after N body bytes ...
    drop_times=K  ... for the first K requests to this file only (default: every request)
    lie=N         claim N more bytes in Content-Length than are sent, then hang up
    nolength=1    no Content-Length at all (chunked)
    gzip=1        send the bytes with Content-Encoding: gzip (a .tar.gz served "compressed")
    need_cookie=k=v   403 unless the request carries that cookie
    need_auth=user:pass   401 + WWW-Authenticate: Basic unless the request carries it
    weak_etag=1   send the ETag as a weak one (W/"..."), which If-Range must not use
    no_validators=1   send neither ETag nor Last-Modified
    no_etag=1     send Last-Modified only
    ignore_if_range=1 serve the Range even when If-Range doesn't match (some CDNs do this)
    max_conns=N   answer `busy` (default 429) to a request beyond N open responses for the file
    busy_first=N  answer `busy` to the file's first N requests (a briefly overloaded server)
    busy_after=N  answer `busy` to every request after the file's first N
    busy_nth=2,3  answer `busy` to exactly these requests for the file (1 = the first)
    busy=503      the status for max_conns / busy_first refusals
    retry_after=X add `Retry-After: X` to those refusals (and to /status/<code>)

The ETag is a hash of the content, so a new version of a file gets a new one; `server.etags`
and `server.modified` override the ETag and Last-Modified per file. If-Range is honoured like a
real server: when it doesn't match the current ETag (strong only) or Last-Modified, the Range is
ignored and the whole new file comes back with 200.

Other routes:

    /r?to=<url>&code=302    redirect to <url> (absolute or relative)
    /loop                   redirects to itself forever
    /status/<code>          answer with that status and a short body
    /set-cookie?k=v&path=/  set a cookie for this host, then redirect to ?next= if given

Every request is recorded in `server.seen` (host, path, headers) for the leak tests.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import re
import secrets
import socket
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiohttp import web
from aiohttp.abc import AbstractResolver, ResolveResult

from moltrex.core.limits import HostLimiter

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
Type = bytes | bytearray  # a file's content (bytearray: big test files built in place)
CHUNK = 16 * 1024


@dataclass(frozen=True)
class Seen:
    method: str
    host: str
    path_qs: str
    headers: dict[str, str]

    def header(self, name: str) -> str | None:
        return next((v for k, v in self.headers.items() if k.lower() == name.lower()), None)


class FakeDns(AbstractResolver):
    """Resolves every `*.test` name to 127.0.0.1 (RFC 2606 reserves .test for exactly this)."""

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        if not (host.endswith(".test") or host in ("localhost", "127.0.0.1")):
            raise OSError(f"FakeDns: refusing to resolve {host!r} (tests stay offline)")
        return [
            {
                "hostname": host,
                "host": "127.0.0.1",
                "port": port,
                "family": socket.AF_INET,
                "proto": 0,
                "flags": socket.AI_NUMERICHOST,
            }
        ]

    async def close(self) -> None:
        return None


class PeakLimiter(HostLimiter):
    """Records the most connections ever held at once per host (measured on OUR side: the
    server only notices a hang-up at its next write, so its own count lags)."""

    def __init__(self, per_host: int) -> None:
        super().__init__(per_host)
        self.peak: dict[str, int] = {}

    async def acquire(self, host: str) -> None:
        await super().acquire(host)
        self.peak[host] = max(self.peak.get(host, 0), self.open_connections(host))


class MisbehavingServer:
    def __init__(self) -> None:
        self.files: dict[str, Type] = {}
        self.etags: dict[str, str] = {}
        self.modified: dict[str, str] = {}  # name -> Last-Modified override
        # name -> bytes/s per connection; unlike ?bps= a test can lift it mid-way
        self.max_speed: dict[str, int] = {}
        self.headers: dict[str, dict[str, str]] = {}  # name -> extra/overriding headers
        self._hashes: dict[str, tuple[Type, str]] = {}  # name -> (content object, its ETag)
        self.new_versions: dict[str, tuple[int, bytes]] = {}  # name -> (after N hits, new bytes)
        self.seen: list[Seen] = []
        self.hits: Counter[str] = Counter()
        self.inflight: Counter[str] = Counter()  # open file responses per host, right now
        self.file_inflight: Counter[str] = Counter()  # ...and per file
        self.file_requests: Counter[str] = Counter()  # every request per file (busy_first)
        self.seen_busy: Counter[str] = Counter()  # refusals sent per file
        self.peak: Counter[str] = Counter()  # the most that were ever open at once, per host
        self.port = 0
        self._runner: web.AppRunner | None = None

    # --- lifecycle ---------------------------------------------------------------------------

    async def start(self) -> None:
        app = web.Application()
        app.router.add_route("*", "/f/{name}", self._file)
        app.router.add_get("/r", self._redirect)
        app.router.add_get("/loop", self._loop)
        app.router.add_get("/status/{code}", self._status)
        app.router.add_get("/set-cookie", self._set_cookie)
        app.middlewares.append(self._record)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        server = site._server  # pyright: ignore[reportPrivateUsage]
        assert server is not None
        self.port = server.sockets[0].getsockname()[1]  # type: ignore[attr-defined]

    async def close(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    def url(self, host: str, path: str) -> str:
        return f"http://{host}:{self.port}{path}"

    def add(self, name: str, data: Type) -> str:
        """Serve `data` at /f/<name>. Returns the path."""
        self.files[name] = data
        return f"/f/{name}"

    def seen_by(self, host: str) -> list[Seen]:
        return [s for s in self.seen if s.host == host]

    # --- handlers ----------------------------------------------------------------------------

    @web.middleware
    async def _record(
        self, request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]
    ) -> web.StreamResponse:
        host = (request.host or "").rsplit(":", 1)[0]
        self.seen.append(Seen(request.method, host, request.path_qs, dict(request.headers)))
        return await handler(request)

    def etag_of(self, name: str) -> str:
        """The ETag the server currently sends for `name` (a strong one)."""
        return self._etag(name, self.files[name])

    def _etag(self, name: str, data: Type) -> str:
        if override := self.etags.get(name):
            return override
        cached = self._hashes.get(name)
        if cached is None or cached[0] is not data:  # hashing 1 GB per request froze the server
            cached = self._hashes[name] = (data, '"' + hashlib.sha256(data).hexdigest()[:16] + '"')
        return cached[1]

    async def _file(self, request: web.Request) -> web.StreamResponse:
        host = (request.host or "").rsplit(":", 1)[0]
        name = request.match_info["name"]
        if refusal := self._busy(request, name):
            self.seen_busy[name] += 1
            return refusal
        self.inflight[host] += 1
        self.file_inflight[name] += 1
        self.peak[host] = max(self.peak[host], self.inflight[host])
        try:
            return await self._serve_file(request)
        finally:
            self.inflight[host] -= 1
            self.file_inflight[name] -= 1

    def _busy(self, request: web.Request, name: str) -> web.Response | None:
        """The max_conns / busy_first refusal for this request, if it gets one."""
        q = request.query
        self.file_requests[name] += 1
        over_cap = "max_conns" in q and self.file_inflight[name] >= int(q["max_conns"])
        early = self.file_requests[name] <= int(q.get("busy_first", 0))
        late = "busy_after" in q and self.file_requests[name] > int(q["busy_after"])
        nth = str(self.file_requests[name]) in q.get("busy_nth", "").split(",")
        if not (over_cap or early or late or nth):
            return None
        code = int(q.get("busy", "429"))
        headers = {"Retry-After": q["retry_after"]} if "retry_after" in q else {}
        return web.Response(status=code, headers=headers, text="too busy, slow down")

    def requests_for(self, name: str) -> list[Seen]:
        return [s for s in self.seen if s.path_qs.startswith(f"/f/{name}")]

    async def _serve_file(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        q = request.query
        if name not in self.files:
            raise web.HTTPNotFound(text="no such file")
        self.hits[name] += 1
        if name in self.new_versions and self.hits[name] > self.new_versions[name][0]:
            self.files[name] = self.new_versions.pop(name)[1]  # a new release replaced the file
        data = self.files[name]

        if (want := q.get("need_cookie")) and want not in request.headers.get("Cookie", ""):
            raise web.HTTPForbidden(text="sign in first")
        if want_auth := q.get("need_auth"):
            expected = "Basic " + base64.b64encode(want_auth.encode()).decode()
            if request.headers.get("Authorization") != expected:
                raise web.HTTPUnauthorized(
                    text="who are you?", headers={"WWW-Authenticate": 'Basic realm="files"'}
                )
        if want_digest := q.get("need_digest"):  # "user:pass"; also_basic=1 offers both
            user, _, password = want_digest.partition(":")
            if not _digest_ok(request, user, password):
                challenge = f'Digest realm="files", qop="auth", nonce="{secrets.token_hex(8)}"'
                if "also_basic" in q:  # Basic would also do: a careful client still picks Digest
                    challenge += ', Basic realm="files"'
                    basic = "Basic " + base64.b64encode(want_digest.encode()).decode()
                    if request.headers.get("Authorization") == basic:
                        challenge = ""
                if challenge:
                    raise web.HTTPUnauthorized(
                        text="who are you?", headers={"WWW-Authenticate": challenge}
                    )

        etag = self._etag(name, data)
        if "weak_etag" in q:
            etag = "W/" + etag
        modified = self.modified.get(name, "Tue, 01 Jan 2030 00:00:00 GMT")
        validators = {} if "no_validators" in q else {"ETag": etag, "Last-Modified": modified}
        if "no_etag" in q:
            validators.pop("ETag", None)

        status, start, end = 200, 0, len(data)
        ranged = "norange" not in q and "gzip" not in q
        if_range = request.headers.get("If-Range")
        still_same = (
            if_range is None
            or "ignore_if_range" in q
            or if_range
            in (
                validators.get("ETag") if not etag.startswith("W/") else None,
                validators.get("Last-Modified"),
            )
        )
        if ranged and still_same and (m := RANGE_RE.match(request.headers.get("Range", ""))):
            first, last = m.groups()
            if first == "" and last:  # suffix range: the last N bytes
                start = max(0, len(data) - int(last))
            else:
                start = int(first or 0)
                end = min(len(data), int(last) + 1) if last else len(data)
            if start >= len(data) or start >= end:
                return web.Response(
                    status=416, headers={"Content-Range": f"bytes */{len(data)}"}, text="bad range"
                )
            status = 206

        body = memoryview(data)[start:end]  # zero-copy: files here can be 1 GB
        headers = {**validators, "Content-Type": "application/octet-stream"}
        headers.update(self.headers.get(name, {}))
        if ranged:
            headers["Accept-Ranges"] = "bytes"
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{len(data)}"
        if "gzip" in q:
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"

        response = web.StreamResponse(status=status, headers=headers)
        if "nolength" in q:
            response.enable_chunked_encoding()
        else:
            response.content_length = len(body) + int(q.get("lie", 0))
        await response.prepare(request)
        if request.method == "HEAD":
            return response

        drop_at = int(q["drop"]) if "drop" in q else None
        if drop_at is not None and "drop_times" in q and self.hits[name] > int(q["drop_times"]):
            drop_at = None
        if "lie" in q:
            drop_at = len(body)
        bps = int(q["bps"]) if "bps" in q else self.max_speed.get(name)

        try:
            return await self._send(
                request, response, body, drop_at, bps, int(q.get("chunk", CHUNK))
            )
        except ConnectionError:  # the client hung up early (a split segment): expected
            return response

    async def _send(
        self,
        request: web.Request,
        response: web.StreamResponse,
        body: bytes | memoryview,
        drop_at: int | None,
        bps: int | None,
        chunk: int = CHUNK,
    ) -> web.StreamResponse:
        sent = 0
        loop, began = asyncio.get_running_loop(), asyncio.get_running_loop().time()
        for offset in range(0, len(body), chunk):
            piece = body[offset : offset + chunk]
            if drop_at is not None and sent + len(piece) > drop_at:
                await response.write(piece[: drop_at - sent])
                _hang_up(request)
                return response
            await response.write(piece)
            sent += len(piece)
            if bps:
                # Sleep only when ahead of schedule: timers are coarse (about 15.6 ms on
                # Windows), so a fixed sleep per chunk would run far slower than asked.
                ahead = sent / bps - (loop.time() - began)
                if ahead > 0:
                    await asyncio.sleep(ahead)
        if drop_at is not None and sent >= drop_at:
            _hang_up(request)
            return response
        await response.write_eof()
        return response

    async def _redirect(self, request: web.Request) -> web.StreamResponse:
        code = int(request.query.get("code", "302"))
        if want_auth := request.query.get("need_auth"):  # a login page that then redirects
            expected = "Basic " + base64.b64encode(want_auth.encode()).decode()
            if request.headers.get("Authorization") != expected:
                raise web.HTTPUnauthorized(headers={"WWW-Authenticate": 'Basic realm="files"'})
        return web.Response(status=code, headers={"Location": request.query["to"]})

    async def _loop(self, request: web.Request) -> web.StreamResponse:
        return web.Response(status=302, headers={"Location": "/loop"})

    async def _status(self, request: web.Request) -> web.StreamResponse:
        code = int(request.match_info["code"])
        q = request.query
        headers = {"Retry-After": q["retry_after"]} if "retry_after" in q else {}
        return web.Response(status=code, headers=headers, text=f"status {code}")

    async def _set_cookie(self, request: web.Request) -> web.StreamResponse:
        nxt = request.query.get("next")
        response = web.Response(status=302 if nxt else 200, text="cookie set")
        if nxt:
            response.headers["Location"] = nxt
        for key, value in request.query.items():
            if key not in ("next", "path"):
                response.set_cookie(key, value, path=request.query.get("path", "/"))
        return response


def _hang_up(request: web.Request) -> None:
    """Close the TCP connection mid-body, like a flaky network or a crashing server."""
    if request.transport is not None:
        request.transport.close()


def _digest_ok(request: web.Request, user: str, password: str) -> bool:
    """Check an RFC 7616 Digest answer (MD5, qop=auth). Any nonce we could have sent is fine:
    the test is about the client, not replay protection."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Digest "):
        return False
    pairs = re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header[7:])
    fields = {key: quoted or token for key, quoted, token in pairs}

    def md5(text: str) -> str:
        return hashlib.md5(text.encode()).hexdigest()  # noqa: S324 - Digest's own algorithm

    ha1 = md5(f"{user}:{fields.get('realm', '')}:{password}")
    ha2 = md5(f"{request.method}:{fields.get('uri', '')}")
    expected = md5(
        f"{ha1}:{fields.get('nonce', '')}:{fields.get('nc', '')}:{fields.get('cnonce', '')}:"
        f"{fields.get('qop', '')}:{ha2}"
    )
    return fields.get("username") == user and fields.get("response") == expected
