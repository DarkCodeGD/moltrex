# SPDX-License-Identifier: GPL-3.0-or-later
"""`moltrex-nmhost` (D6, D59): relays both ways, starts Moltrex only when asked, keeps strangers
and broken frames out, keeps stdout clean, and ends when either side does."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

import pytest

from moltrex.ipc import protocol
from moltrex.ipc.framing import MAX_MESSAGE, encode, read_frame
from moltrex.ipc.server import LocalServer
from moltrex.nmhost import FIREFOX_EXTENSION_ID, Host, caller_allowed
from tests.ipc.sessions import RULES, FakeBrowser, hello, serve

pytestmark = pytest.mark.linux  # AF_UNIX sockets; Windows gets a named pipe later (D35)

FIREFOX_ARGV = ["/home/u/.mozilla/native-messaging-hosts/io.github.darkcodegd.moltrex.json",
                FIREFOX_EXTENSION_ID]  # fmt: skip


@dataclass
class Port:
    """The browser's end of a host: write to its stdin, read its stdout."""

    to_host: BinaryIO
    from_host: BinaryIO
    thread: threading.Thread
    exit_code: list[int] = field(default_factory=list[int])
    launched: list[float] = field(default_factory=list[float])

    def send(self, message: dict[str, object]) -> None:
        self.to_host.write(encode(message))
        self.to_host.flush()

    def receive(self) -> dict[str, Any] | None:
        body = read_frame(self.from_host.read)
        return None if body is None else json.loads(body)

    def close(self) -> None:
        self.to_host.close()

    def ended(self, timeout: float = 5.0) -> int:
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the host didn't exit"
        if not self.to_host.closed:
            self.close()  # as the browser does once the host is gone: frees its reader thread
        return self.exit_code[0]


@pytest.fixture
def runtime(isolated_runtime: Path) -> Path:
    return isolated_runtime / "moltrex"


@pytest.fixture
def browser() -> FakeBrowser:
    return FakeBrowser()


@pytest.fixture
def moltrex(runtime: Path, browser: FakeBrowser) -> Iterator[LocalServer]:
    server = serve(runtime, browser)
    yield server
    server.close()


def start_host(runtime: Path, argv: list[str] | None = None, **options: Any) -> Port:
    host_in_r, host_in_w = os.pipe()
    host_out_r, host_out_w = os.pipe()
    stdin, to_host = os.fdopen(host_in_r, "rb"), os.fdopen(host_in_w, "wb")
    stdout, from_host = os.fdopen(host_out_w, "wb"), os.fdopen(host_out_r, "rb")
    launched: list[float] = []
    options.setdefault("launch", lambda: launched.append(time.monotonic()))
    host = Host(stdin, stdout, runtime=runtime, **options)
    port = Port(to_host, from_host, threading.Thread(daemon=True), launched=launched)

    def run() -> None:
        try:
            port.exit_code.append(host.run(FIREFOX_ARGV if argv is None else argv))
        finally:
            stdout.close()  # the process would exit here: the browser sees the port close

    port.thread = threading.Thread(target=run, daemon=True)
    port.thread.start()
    return port


# --- who may call ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "allowed"),
    [
        (FIREFOX_ARGV, True),
        (["/x.json", "someone-else@example.org"], False),
        (["chrome-extension://abcdefghijklmnopabcdefghijklmnop/"], True),
        (["chrome-extension://abcdefghijklmnopabcdefghijklmnop/", "--parent-window=0"], True),
        (["chrome-extension://ponmlkjihgfedcbaponmlkjihgfedcba/"], False),
        (["chrome-extension://"], False),
        ([], False),
        ([FIREFOX_EXTENSION_ID], False),
    ],
)
def test_only_moltrexs_own_extensions_are_callers(argv: list[str], allowed: bool) -> None:
    ids = frozenset({"abcdefghijklmnopabcdefghijklmnop"})
    assert caller_allowed(argv, chromium=ids) is allowed


def test_a_stranger_is_turned_away_before_anything_connects(
    runtime: Path, moltrex: LocalServer
) -> None:
    port = start_host(runtime, argv=["/x.json", "someone-else@example.org"])
    reply = port.receive()
    assert reply is not None and reply["code"] == "unreachable"
    assert port.ended() == 1
    assert moltrex.sessions() == []


# --- relaying --------------------------------------------------------------------------------


def test_a_session_relays_both_ways_and_ends_with_the_port(
    runtime: Path, moltrex: LocalServer, browser: FakeBrowser
) -> None:
    port = start_host(runtime)
    port.send(hello())
    welcome = port.receive()
    assert welcome is not None and (welcome["type"], welcome["re"]) == ("welcome", 1)
    port.send({"v": 1, "type": "get_status", "id": 2})
    assert port.receive() == {"v": 1, "type": "status", "re": 2, "speed": 0, "downloads": []}
    assert moltrex.broadcast(protocol.reply("rules", rules=RULES)) == 1  # pushed by the app
    assert port.receive() == {"v": 1, "type": "rules", "rules": RULES}
    port.close()  # the browser closes the port
    assert port.ended() == 0
    assert browser.closed.wait(5)
    assert port.launched == []  # Moltrex was running: nobody started another


def test_replies_pass_through_late_and_out_of_order(
    runtime: Path, moltrex: LocalServer, browser: FakeBrowser
) -> None:
    port = start_host(runtime)
    port.send(hello())
    port.receive()
    port.send({"v": 1, "type": "catch", "id": 2, "download": {"url": "https://a.test/f.iso"}})
    browser.wait_for(protocol.Catch)
    port.send({"v": 1, "type": "get_status", "id": 3})
    reply = port.receive()
    assert reply is not None and reply["re"] == 3
    browser.answer(2)
    reply = port.receive()
    assert reply is not None and (reply["type"], reply["re"]) == ("caught", 2)
    port.close()
    port.ended()


def test_moltrex_quitting_closes_the_port(runtime: Path, browser: FakeBrowser) -> None:
    server = serve(runtime, browser)
    port = start_host(runtime)
    port.send(hello())
    port.receive()
    server.close()
    assert port.receive() is None  # the browser sees the port close
    assert port.ended() == 0


def test_a_bad_envelope_is_refused_and_the_session_goes_on(
    runtime: Path, moltrex: LocalServer
) -> None:
    port = start_host(runtime)
    port.send(hello())
    port.receive()
    port.send({"v": "one", "type": "get_status", "id": 2})
    reply = port.receive()
    assert reply is not None and reply["code"] == "bad_request"
    port.send({"v": 1, "type": "get_status", "id": 3})
    reply = port.receive()
    assert reply is not None and reply["re"] == 3
    port.close()
    port.ended()


def test_an_oversized_frame_ends_the_session(runtime: Path, moltrex: LocalServer) -> None:
    port = start_host(runtime)
    port.send(hello())
    port.receive()
    port.to_host.write(struct.pack("<I", MAX_MESSAGE + 1))
    port.to_host.flush()
    reply = port.receive()
    assert reply is not None and "too large" in reply["message"]
    assert port.receive() is None
    assert port.ended() == 0


def test_a_session_starts_with_hello(runtime: Path, moltrex: LocalServer) -> None:
    port = start_host(runtime)
    port.send({"v": 1, "type": "get_status", "id": 4})
    reply = port.receive()
    assert reply is not None and (reply["code"], reply["re"]) == ("bad_request", 4)
    assert port.ended() == 1


def test_a_port_closed_before_a_word_just_ends(runtime: Path) -> None:
    port = start_host(runtime)
    port.close()
    assert port.ended() == 0


# --- starting Moltrex --------------------------------------------------------------------------


def test_just_looking_never_starts_moltrex(runtime: Path) -> None:
    port = start_host(runtime)
    port.send(hello(start=False))
    assert port.receive() == {
        "v": 1, "type": "error", "re": 1, "code": "not_running",
        "message": "Moltrex isn't running.",
    }  # fmt: skip
    assert port.ended() == 0
    assert port.launched == []


def test_a_catch_starts_moltrex_and_waits_for_it(runtime: Path, browser: FakeBrowser) -> None:
    servers: list[LocalServer] = []

    def launch() -> None:  # Moltrex takes a moment to open its socket
        threading.Timer(0.3, lambda: servers.append(serve(runtime, browser))).start()

    port = start_host(runtime, launch=launch)
    try:
        port.send(hello(start=True))
        welcome = port.receive()
        assert welcome is not None and welcome["type"] == "welcome"
    finally:
        port.close()
        port.ended()
        for server in servers:
            server.close()


def test_a_moltrex_that_never_starts_is_reported(runtime: Path) -> None:
    port = start_host(runtime, start_wait=0.3)
    port.send(hello(start=True))
    reply = port.receive()
    assert reply is not None and (reply["code"], reply["re"]) == ("unreachable", 1)
    assert len(port.launched) == 1
    assert port.ended() == 0


# --- the real console script ----------------------------------------------------------------------


def test_the_console_script_keeps_stdout_for_the_protocol(isolated_runtime: Path) -> None:
    """The real entry point, as a browser runs it: the only bytes on stdout are frames, even
    though it logs (to its own file) on the way."""
    env = {**os.environ, "XDG_RUNTIME_DIR": str(isolated_runtime), "MOLTREX_DEBUG": "1"}
    done = subprocess.run(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "moltrex.nmhost", *FIREFOX_ARGV],
        input=encode(hello(start=False)),
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()
    (length,) = struct.unpack("<I", done.stdout[:4])
    assert len(done.stdout) == 4 + length  # one frame, nothing else
    assert json.loads(done.stdout[4:])["code"] == "not_running"


def test_the_real_host_exits_cleanly_when_moltrex_quits_mid_session(
    isolated_runtime: Path, browser: FakeBrowser
) -> None:
    """With a session open, the relay thread is blocked reading stdin when Moltrex quits. A
    plain interpreter shutdown can abort on that thread's lock on stdin; `main` must not."""
    server = serve(isolated_runtime / "moltrex", browser)
    env = {**os.environ, "XDG_RUNTIME_DIR": str(isolated_runtime)}
    host = subprocess.Popen(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "moltrex.nmhost", *FIREFOX_ARGV],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert host.stdin is not None and host.stdout is not None
        host.stdin.write(encode(hello()))
        host.stdin.flush()
        body = read_frame(host.stdout.read)
        assert body is not None and json.loads(body)["type"] == "welcome"
        server.close()  # Moltrex quits; the browser keeps its end of stdin open
        assert host.wait(timeout=10) == 0, host.stderr.read().decode() if host.stderr else ""
        assert host.stdout.read() == b""
    finally:
        host.kill()
        host.communicate()
        server.close()
