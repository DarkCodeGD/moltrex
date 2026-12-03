# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's local socket (D35): how a second launch, and later the browser bridge, reach the
running Moltrex.

A Unix socket in the runtime dir (`$XDG_RUNTIME_DIR/moltrex/moltrex.sock`): the folder is
0700 and the socket 0600, so only this user's processes can connect. It's served by its own
thread, one short-lived thread per connection, never on the core's loop: like the Qt UI, it
reaches the core only through the callbacks the composition root hands it (which go through
`CoreRunner.call`, D2). This package never imports the core.

Only the process holding the instance lock (`platform.instance`) starts a server, so a socket
file left behind by a crash is safely replaced.

Windows has no Unix sockets in Python's socketserver; it gets a named pipe in Phase 3 (D35).
Until then `SUPPORTED` is False there and Moltrex simply runs without the socket.
"""

from __future__ import annotations

import logging
import os
import socket
import socketserver
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from moltrex.ipc import protocol
from moltrex.ipc.framing import ProtocolError, receive, send

log = logging.getLogger(__name__)

SOCKET_NAME = "moltrex.sock"
MAX_SOCKET_PATH = 100  # sun_path holds 108 bytes on Linux (104 on macOS), terminator included
IDLE_TIMEOUT = 10.0  # seconds a connection may sit silent before it's closed
SUPPORTED = sys.platform != "win32"


@dataclass(frozen=True, slots=True)
class Opened:
    """What adding the URLs of an `open` request did."""

    added: Sequence[str] = ()  # job ids
    failed: Sequence[tuple[str, str]] = field(default=())  # (url, plain-language reason)


@dataclass(frozen=True, slots=True)
class Handlers:
    """What the app does for each request. Called on the connection's thread."""

    add: Callable[[tuple[str, ...]], Opened]  # queue these links
    show: Callable[[str], None]  # bring the window forward, with its activation token or ""
    version: str


def socket_path(folder: Path) -> Path:
    return folder / SOCKET_NAME


class LocalServer:
    def __init__(self, folder: Path, handlers: Handlers) -> None:
        self.path = socket_path(folder)
        self._handlers = handlers
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Bind and serve in the background. Call only while holding the instance lock."""
        if sys.platform == "win32":
            raise OSError("the local socket isn't available on Windows yet")
        if len(os.fsencode(self.path)) > MAX_SOCKET_PATH:
            raise OSError(f"the socket path is too long for the system: {self.path}")
        folder = self.path.parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
        self.path.unlink(missing_ok=True)  # left by a crash: we hold the lock, so it's stale
        server = _Server(str(self.path), _Connection)
        server.handlers = self._handlers
        self.path.chmod(0o600)
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="moltrex-ipc",
            daemon=True,
        )  # fmt: skip
        self._thread.start()
        log.info("listening on %s", self.path)

    def close(self) -> None:
        """Stop accepting, wait for the serving thread, remove the socket file."""
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.path.unlink(missing_ok=True)


if sys.platform != "win32":  # UnixStreamServer doesn't exist there

    class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True  # a stuck client never keeps the app from quitting
        handlers: Handlers


class _Connection(socketserver.BaseRequestHandler):
    """One client: requests and replies until it hangs up, goes quiet, or breaks the rules."""

    server: _Server  # pyright: ignore[reportIncompatibleVariableOverride]

    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.settimeout(IDLE_TIMEOUT)
        while True:
            try:
                message = receive(sock)
            except ProtocolError as exc:
                self._reply_once(sock, protocol.error_for(exc))
                return  # the stream can't be trusted any more: hang up
            except OSError:  # timed out or reset
                return
            if message is None:
                return
            request: protocol.Request | None = None
            try:
                request = protocol.parse(message)
                answer = self._answer(request)
            except ProtocolError as exc:
                answer = protocol.error_for(exc)  # a bad request, but the framing is fine
            except Exception:
                log.exception("local socket request failed")
                answer = protocol.error(
                    "Moltrex couldn't do that. The log has the details.",
                    code="failed", re=getattr(request, "id", None),
                )  # fmt: skip
            if not self._reply_once(sock, answer):
                return

    def _answer(self, request: protocol.Request) -> dict[str, object]:
        handlers = self.server.handlers
        match request:
            case protocol.Ping(id=re):
                return protocol.reply("pong", re=re, app="moltrex", version=handlers.version)
            case protocol.Show(activation_token=token, id=re):
                handlers.show(token)
                return protocol.reply("shown", re=re)
            case protocol.Open(urls=urls, id=re):
                done = handlers.add(urls)
                failed = [{"url": url, "message": why} for url, why in done.failed]
                return protocol.reply("opened", re=re, added=list(done.added), failed=failed)
            case _:  # the browser's messages: sessions arrive with the host stub (Phase 3)
                return protocol.error(
                    "Moltrex doesn't take messages from the browser yet.",
                    code="unsupported", re=getattr(request, "id", None),
                )  # fmt: skip

    @staticmethod
    def _reply_once(sock: socket.socket, answer: dict[str, object]) -> bool:
        try:
            send(sock, answer)
        except OSError:
            return False
        return True
