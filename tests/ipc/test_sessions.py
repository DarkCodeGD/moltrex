# SPDX-License-Identifier: GPL-3.0-or-later
"""Browser sessions on the app's socket (D59): opened by hello, never timed out, replies late
and in any order, pushes from the app, and a clean end."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

import moltrex.ipc.server as server_module
from moltrex.ipc import protocol
from moltrex.ipc.framing import receive, send
from moltrex.ipc.server import LocalServer
from tests.ipc.sessions import RULES, FakeBrowser, hello, serve

pytestmark = pytest.mark.linux  # AF_UNIX servers; Windows gets a named pipe later (D35)


@pytest.fixture
def browser() -> FakeBrowser:
    return FakeBrowser()


@pytest.fixture
def server(isolated_runtime: Path, browser: FakeBrowser) -> Iterator[LocalServer]:
    served = serve(isolated_runtime / "moltrex", browser)
    yield served
    served.close()


def connect(server: LocalServer) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5)
    sock.connect(str(server.path))
    return sock


def open_session(server: LocalServer) -> socket.socket:
    sock = connect(server)
    send(sock, hello())
    welcome = receive(sock)
    assert welcome == {
        "v": 1, "type": "welcome", "re": 1, "protocol": 1, "app_version": "9.9",
        "features": ["catch", "status", "rules"], "rules": RULES,
    }  # fmt: skip
    return sock


def test_a_session_outlives_the_idle_timeout(
    server: LocalServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_module, "IDLE_TIMEOUT", 0.2)
    with open_session(server) as sock:
        time.sleep(0.6)
        send(sock, {"v": 1, "type": "get_status", "id": 2})
        assert receive(sock) == {"v": 1, "type": "status", "re": 2, "speed": 0, "downloads": []}


def test_replies_come_late_and_in_any_order(server: LocalServer, browser: FakeBrowser) -> None:
    with open_session(server) as sock:
        send(sock, {"v": 1, "type": "catch", "id": 2, "download": {"url": "https://a.test/f"}})
        browser.wait_for(protocol.Catch)
        send(sock, {"v": 1, "type": "get_status", "id": 3})
        reply = receive(sock)
        assert reply is not None and reply["re"] == 3  # answered while the question waits
        browser.answer(2)
        reply = receive(sock)
        assert reply is not None and (reply["type"], reply["re"]) == ("caught", 2)


def test_the_app_pushes_to_every_open_session(server: LocalServer) -> None:
    with open_session(server) as one, open_session(server) as two:
        assert server.broadcast(protocol.reply("rules", rules=RULES)) == 2
        for sock in (one, two):
            assert receive(sock) == {"v": 1, "type": "rules", "rules": RULES}


def test_the_app_asks_and_the_extension_replies(server: LocalServer, browser: FakeBrowser) -> None:
    with open_session(server) as sock:
        session = browser.sessions[0]
        assert session.request("open_page", url="https://a.test/") == 1
        assert session.request("open_page", url="https://a.test/") == 2
        assert receive(sock) == {"v": 1, "type": "open_page", "id": 1, "url": "https://a.test/"}
        send(sock, {"v": 1, "type": "page_opened", "re": 1, "ok": True})
        assert browser.wait_for(protocol.PageOpened) == protocol.PageOpened(1, True)


def test_a_bug_in_the_app_answers_that_request_with_failed(server: LocalServer) -> None:
    with open_session(server) as sock:
        send(sock, {"v": 1, "type": "get_rules", "id": 4})  # the fake raises
        reply = receive(sock)
        assert reply is not None and (reply["code"], reply["re"]) == ("failed", 4)
        send(sock, {"v": 1, "type": "get_status", "id": 5})  # and the session goes on
        reply = receive(sock)
        assert reply is not None and reply["re"] == 5


def test_a_closed_session_is_forgotten(server: LocalServer, browser: FakeBrowser) -> None:
    with open_session(server):
        pass
    assert browser.closed.wait(5)
    deadline = time.monotonic() + 5
    while server.sessions() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.sessions() == []
    assert browser.sessions[0].send(protocol.reply("rules", rules=RULES)) is False


def test_browser_messages_need_a_session(server: LocalServer) -> None:
    with connect(server) as sock:
        send(sock, {"v": 1, "type": "get_status", "id": 2})
        reply = receive(sock)
        assert reply is not None and (reply["code"], reply["re"]) == ("bad_request", 2)


def test_a_second_hello_is_refused(server: LocalServer) -> None:
    with open_session(server) as sock:
        send(sock, hello(id=2))
        reply = receive(sock)
        assert reply is not None and (reply["type"], reply["re"]) == ("error", 2)


def test_a_moltrex_without_browser_support_turns_hello_away(isolated_runtime: Path) -> None:
    served = serve(isolated_runtime / "moltrex", None)
    try:
        with connect(served) as sock:
            send(sock, hello())
            reply = receive(sock)
            assert reply is not None and (reply["code"], reply["re"]) == ("unsupported", 1)
            send(sock, {"v": 1, "type": "ping", "id": 2})  # still a plain connection
            reply = receive(sock)
            assert reply is not None and reply["type"] == "pong"
    finally:
        served.close()


def test_second_launch_requests_still_work_inside_a_session(server: LocalServer) -> None:
    with open_session(server) as sock:
        send(sock, {"v": 1, "type": "show", "id": 7})
        assert receive(sock) == {"v": 1, "type": "shown", "re": 7}


def test_a_browser_that_stops_reading_costs_the_writer_seconds_not_forever(
    server: LocalServer, browser: FakeBrowser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host that stops reading would fill the socket's buffer, and a plain blocking write
    would then wait forever: the browser side's worker with it. The write gives up instead,
    and the session ends."""
    monkeypatch.setattr(server_module.Session, "SEND_TIMEOUT", 0.3)
    with open_session(server):  # never read from again
        session = browser.sessions[0]
        big = protocol.reply("rules", rules={**RULES, "skip_types": ["x" * 30] * 200})
        sent: list[int] = []

        def write_until_refused() -> None:
            while session.send(big) and len(sent) < 10_000:
                sent.append(1)

        writer = threading.Thread(target=write_until_refused, daemon=True)
        writer.start()
        writer.join(5)
        assert not writer.is_alive(), "a write to a browser that stopped reading never ended"
        assert len(sent) < 10_000, "the buffer never filled"
        assert session.closed
