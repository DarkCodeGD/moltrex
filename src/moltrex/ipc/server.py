# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's local socket (D35): how a second launch and the browser's extension (through
`moltrex-nmhost`, D59) reach the running Moltrex.

A Unix socket in the runtime dir (`$XDG_RUNTIME_DIR/moltrex/moltrex.sock`): the folder is
0700 and the socket 0600, so only this user's processes can connect. It's served by its own
thread, one short-lived thread per connection, never on the core's loop: like the Qt UI, it
reaches the core only through the callbacks the composition root hands it (which go through
`CoreRunner.call`, D2). This package never imports the core.

A connection is either a second launch's (requests answered in order, dropped after 10 s of
silence) or, once it says `hello`, a browser extension's **session** (docs/PROTOCOL.md): it
stays open, replies may come late and in any order, and the app may push messages to it, all
through `Session`, whose writes are safe from any thread.

Only the process holding the instance lock (`platform.instance`) starts a server, so a socket
file left behind by a crash is safely replaced.

Windows has no Unix sockets in Python's socketserver; it gets a named pipe in Phase 3 (D35).
Until then `SUPPORTED` is False there and Moltrex simply runs without the socket.
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import socketserver
import struct
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Protocol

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


class Session:
    """One browser extension's open connection (D59). `send` and `request` are safe from any
    thread and never raise: a session that went away just stops taking messages."""

    #: A write that can't finish in this long means the host stopped reading: the session ends
    #: instead of stalling whoever was writing (the browser side's worker, D59).
    SEND_TIMEOUT = 5.0

    def __init__(self, sock: socket.socket, hello: protocol.Hello) -> None:
        self.hello = hello
        self._sock = sock
        seconds = int(self.SEND_TIMEOUT)
        micros = int((self.SEND_TIMEOUT - seconds) * 1_000_000)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", seconds, micros))
        self._lock = threading.Lock()
        self._ids = count(1)  # the app numbers its own requests
        self.closed = False

    def send(self, message: Mapping[str, object]) -> bool:
        with self._lock:
            if self.closed:
                return False
            try:
                send(self._sock, message)
            except (OSError, ProtocolError):
                log.warning("couldn't send a %s to the browser", message.get("type"))
                self.closed = True
                return False
            return True

    def reply(self, re: int, kind: str, **fields: object) -> bool:
        return self.send(protocol.reply(kind, re=re, **fields))

    def request(self, kind: str, **fields: object) -> int | None:
        """Ask the extension something (`open_page`); its reply arrives as a request with
        `re`. Returns the id used, or None if the session is gone."""
        ident = next(self._ids)
        ok = self.send({"v": protocol.VERSION, "type": kind, "id": ident, **fields})
        return ident if ok else None

    def end(self) -> None:
        """Close the session from the app's side: the host exits, and the browser's port
        closes with it."""
        with self._lock:
            self.closed = True
            with contextlib.suppress(OSError):
                self._sock.shutdown(socket.SHUT_RDWR)

    def _close(self) -> None:
        with self._lock:
            self.closed = True


class Browser(Protocol):
    """What the app does for browser sessions. Called on the session's connection thread;
    replies may be sent later from any thread through the session."""

    def welcome(self, session: Session) -> Mapping[str, object]:
        """A new session: the `welcome`'s fields besides the version (features, rules)."""
        ...

    def receive(self, session: Session, request: protocol.Request) -> None:
        """A request or event from the extension. Reply with `session.reply(request.id, ...)`,
        now or later; raising sends a `failed` error instead."""
        ...

    def close(self, session: Session) -> None:
        """The session ended: forget it, and settle anything it was waiting for."""
        ...


@dataclass(frozen=True, slots=True)
class Handlers:
    """What the app does for each request. Called on the connection's thread."""

    add: Callable[[tuple[str, ...]], Opened]  # queue these links
    show: Callable[[str], None]  # bring the window forward, with its activation token or ""
    version: str
    browser: Browser | None = None  # None: browser sessions are turned away as unsupported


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
        server.sessions = set()
        server.sessions_lock = threading.Lock()
        self.path.chmod(0o600)
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="moltrex-ipc",
            daemon=True,
        )  # fmt: skip
        self._thread.start()
        log.info("listening on %s", self.path)

    def sessions(self) -> list[Session]:
        server = self._server
        if server is None:
            return []
        with server.sessions_lock:
            return list(server.sessions)

    def broadcast(self, message: Mapping[str, object]) -> int:
        """Send an event to every open browser session; returns how many took it."""
        return sum(session.send(message) for session in self.sessions())

    def close(self) -> None:
        """Stop accepting, wait for the serving thread, remove the socket file."""
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        with server.sessions_lock:  # their threads would outlive the server otherwise
            open_sessions = list(server.sessions)
        for session in open_sessions:
            session.end()
        server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.path.unlink(missing_ok=True)


if sys.platform != "win32":  # UnixStreamServer doesn't exist there

    class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True  # a stuck client never keeps the app from quitting
        handlers: Handlers
        sessions: set[Session]
        sessions_lock: threading.Lock


class _Connection(socketserver.BaseRequestHandler):
    """One client: requests and replies until it hangs up, goes quiet, or breaks the rules. A
    `hello` turns it into a browser session, which never goes quiet on its own."""

    server: _Server  # pyright: ignore[reportIncompatibleVariableOverride]

    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.settimeout(IDLE_TIMEOUT)
        session: Session | None = None
        try:
            while True:
                try:
                    message = receive(sock)
                except ProtocolError as exc:
                    self._say(sock, session, protocol.error_for(exc))
                    return  # the stream can't be trusted any more: hang up
                except OSError:  # timed out or reset
                    return
                if message is None:
                    return
                request: protocol.Request | None = None
                try:
                    request = protocol.parse(message)
                    if session is None and isinstance(request, protocol.Hello):
                        session = self._open_session(sock, request)
                        continue
                    answer = self._answer(request, session)
                except ProtocolError as exc:
                    answer = protocol.error_for(exc)  # a bad request, but the framing is fine
                except Exception:
                    log.exception("local socket request failed")
                    answer = protocol.error(
                        "Moltrex couldn't do that. The log has the details.",
                        code="failed", re=getattr(request, "id", None),
                    )  # fmt: skip
                if answer is not None and not self._say(sock, session, answer):
                    return
        finally:
            if session is not None:
                self._close_session(session)

    def _open_session(self, sock: socket.socket, hello: protocol.Hello) -> Session | None:
        browser = self.server.handlers.browser
        if browser is None:
            self._say(sock, None, protocol.error(
                "This Moltrex doesn't take messages from the browser yet.",
                code="unsupported", re=hello.id,
            ))  # fmt: skip
            return None
        session = Session(sock, hello)
        welcome = browser.welcome(session)
        sock.settimeout(None)  # a session stays open until one side closes it
        with self.server.sessions_lock:
            self.server.sessions.add(session)
        session.reply(
            hello.id, "welcome", protocol=hello.version,
            app_version=self.server.handlers.version, **welcome,
        )  # fmt: skip
        log.info("browser session opened (%s %s)", hello.browser, hello.client_version or "?")
        return session

    def _close_session(self, session: Session) -> None:
        session._close()  # pyright: ignore[reportPrivateUsage]
        with self.server.sessions_lock:
            self.server.sessions.discard(session)
        browser = self.server.handlers.browser
        if browser is not None:
            try:
                browser.close(session)
            except Exception:
                log.exception("closing a browser session failed")
        log.info("browser session closed")

    def _answer(
        self, request: protocol.Request, session: Session | None
    ) -> dict[str, object] | None:
        """The reply to send now, or None when there's none (an event, or a reply that comes
        later through the session)."""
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
            case protocol.Hello(id=re):
                return protocol.error("The session is already open.", re=re)
            case _ if session is None or handlers.browser is None:
                return protocol.error(
                    'A browser message needs a session: send "hello" first.',
                    code="bad_request", re=getattr(request, "id", None),
                )  # fmt: skip
            case _:
                handlers.browser.receive(session, request)
                return None

    @staticmethod
    def _say(sock: socket.socket, session: Session | None, answer: dict[str, object]) -> bool:
        if session is not None:
            return session.send(answer)
        return _Connection._reply_once(sock, answer)

    @staticmethod
    def _reply_once(sock: socket.socket, answer: dict[str, object]) -> bool:
        try:
            send(sock, answer)
        except OSError:
            return False
        return True
