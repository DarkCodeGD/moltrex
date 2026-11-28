# SPDX-License-Identifier: GPL-3.0-or-later
"""Tiny, real proxies for the integration tests: SOCKS4/5 and an HTTP forward proxy.

Like FakeDns, both send every connection to 127.0.0.1 (the test server), whatever name they're
asked for, and they record what they saw: which destination (as a name or an IP), which
credentials, and how many bytes came back through them. That's what lets a test prove a
download really went through the proxy, and that names were (or weren't) looked up there.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import struct
from dataclasses import dataclass, field


@dataclass
class Tunnel:
    dest: str  # the name or IP the client asked for
    port: int
    by_name: bool  # True: the client sent a host NAME (the proxy did the lookup)
    user: str | None = None


@dataclass
class _Proxy:
    user: str | None = None
    password: str | None = None
    tunnels: list[Tunnel] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)  # HTTP proxy only
    downstream: int = 0  # bytes relayed back to the client
    relayed: asyncio.Event = field(default_factory=asyncio.Event)  # set on the first byte back
    refused: int = 0  # handshakes refused for bad credentials
    port: int = 0
    _server: asyncio.Server | None = None
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._on_client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        # Cancel the handlers BEFORE wait_closed(): since Python 3.12 it waits for every client
        # connection, and a client's pooled keep-alive socket can idle for 15 s.
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._server is not None:
            await self._server.wait_closed()

    def url(self, scheme: str, *, user: str | None = None, password: str | None = None) -> str:
        auth = f"{user}:{password}@" if user is not None else ""
        return f"{scheme}://{auth}127.0.0.1:{self.port}"

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            await self.handle(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self._tasks.discard(task)
            writer.close()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raise NotImplementedError

    async def relay(
        self,
        client: tuple[asyncio.StreamReader, asyncio.StreamWriter],
        port: int,
        first: bytes = b"",
    ) -> None:
        up_r, up_w = await asyncio.open_connection("127.0.0.1", port)
        if first:
            up_w.write(first)

        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, *, down: bool) -> None:
            with contextlib.suppress(ConnectionError):
                while data := await src.read(65536):
                    if down:
                        self.downstream += len(data)
                        self.relayed.set()
                    dst.write(data)
                    await dst.drain()
            with contextlib.suppress(OSError):
                dst.write_eof()

        try:
            await asyncio.gather(
                pipe(client[0], up_w, down=False), pipe(up_r, client[1], down=True)
            )
        finally:
            up_w.close()


class SocksProxy(_Proxy):
    """SOCKS5 (no auth, or username/password) and SOCKS4, CONNECT only."""

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        version = (await reader.readexactly(1))[0]
        if version == 4:
            await self._socks4(reader, writer)
        elif version == 5:
            await self._socks5(reader, writer)

    async def _socks5(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        methods = await reader.readexactly((await reader.readexactly(1))[0])
        user: str | None = None
        if self.user is not None:
            if 2 not in methods:
                writer.write(b"\x05\xff")
                return
            writer.write(b"\x05\x02")
            await reader.readexactly(1)  # sub-negotiation version
            name = (await reader.readexactly((await reader.readexactly(1))[0])).decode()
            secret = (await reader.readexactly((await reader.readexactly(1))[0])).decode()
            if (name, secret) != (self.user, self.password):
                self.refused += 1
                writer.write(b"\x01\x01")
                return
            writer.write(b"\x01\x00")
            user = name
        else:
            writer.write(b"\x05\x00")
        _ver, _cmd, _rsv, atyp = await reader.readexactly(4)
        if atyp == 1:
            dest = socket.inet_ntop(socket.AF_INET, await reader.readexactly(4))
        elif atyp == 4:
            dest = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
        else:
            dest = (await reader.readexactly((await reader.readexactly(1))[0])).decode()
        (port,) = struct.unpack("!H", await reader.readexactly(2))
        self.tunnels.append(Tunnel(dest, port, by_name=atyp == 3, user=user))
        writer.write(b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", port))
        await writer.drain()
        await self.relay((reader, writer), port)

    async def _socks4(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _cmd, port, ip = struct.unpack("!BH4s", await reader.readexactly(7))
        user = (await reader.readuntil(b"\x00"))[:-1].decode() or None
        dest = socket.inet_ntoa(ip)
        by_name = dest.startswith("0.0.0.") and dest != "0.0.0.0"  # noqa: S104 - SOCKS4a marker
        if by_name:
            dest = (await reader.readuntil(b"\x00"))[:-1].decode()
        self.tunnels.append(Tunnel(dest, port, by_name=by_name, user=user))
        writer.write(b"\x00\x5a" + struct.pack("!H", port) + ip)
        await writer.drain()
        await self.relay((reader, writer), port)


class HttpProxy(_Proxy):
    """A forward proxy: absolute-URL requests for http, CONNECT tunnels for https.

    Every forwarded request gets `Connection: close`, so one client connection carries one
    request and the proxy never has to parse a response."""

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        request_line, *lines = head.split("\r\n")[:-2]
        method, target, version = request_line.split(" ")
        headers = dict(line.split(": ", 1) for line in lines)
        self.headers_seen.append(headers)
        if self.user is not None:
            import base64

            expected = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
            if headers.get("Proxy-Authorization") != expected:
                self.refused += 1
                writer.write(
                    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                    b'Proxy-Authenticate: Basic realm="test"\r\nContent-Length: 0\r\n'
                    b"Connection: close\r\n\r\n"
                )
                await writer.drain()
                return
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            self.tunnels.append(Tunnel(host, int(port), by_name=True, user=self.user))
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            await self.relay((reader, writer), int(port))
            return
        # absolute-form: http://host:port/path?query
        rest = target.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.rpartition(":") if ":" in hostport else (hostport, "", "80")
        self.tunnels.append(Tunnel(host, int(port), by_name=True, user=self.user))
        forwarded = {
            k: v
            for k, v in headers.items()
            if k.lower() not in ("proxy-authorization", "proxy-connection", "connection")
        }
        forwarded["Connection"] = "close"
        out = f"{method} /{path} {version}\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in forwarded.items()
        )
        await self.relay((reader, writer), int(port), first=(out + "\r\n").encode("latin-1"))


def closed_port() -> int:
    """A port nothing listens on (bound, then released)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
