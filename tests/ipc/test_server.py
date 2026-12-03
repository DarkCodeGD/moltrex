# SPDX-License-Identifier: GPL-3.0-or-later
"""The local socket server (D35): answers good requests, survives bad ones, stays private."""

from __future__ import annotations

import random
import socket
import struct
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

import moltrex.ipc.server as server_module
from moltrex.ipc import client
from moltrex.ipc.framing import MAX_MESSAGE, ProtocolError, receive, send
from moltrex.ipc.server import Handlers, LocalServer, Opened

pytestmark = pytest.mark.linux  # AF_UNIX servers; Windows gets a named pipe later (D35)


class Recorder:
    def __init__(self) -> None:
        self.opened: list[tuple[str, ...]] = []
        self.shown = threading.Event()
        self.tokens: list[str] = []

    def add(self, urls: tuple[str, ...]) -> Opened:
        self.opened.append(urls)
        if urls[0] == "boom":
            raise RuntimeError("a bug in the app")
        good = [u for u in urls if u.startswith("https://")]
        bad = [(u, "Moltrex can't download this kind of link.") for u in urls if u not in good]
        return Opened(added=[f"job-{i}" for i, _ in enumerate(good)], failed=bad)

    def show(self, activation_token: str) -> None:
        self.tokens.append(activation_token)
        self.shown.set()


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def served(isolated_runtime: Path, recorder: Recorder) -> Iterator[Path]:
    folder = isolated_runtime / "moltrex"
    server = LocalServer(folder, Handlers(add=recorder.add, show=recorder.show, version="9.9"))
    server.start()
    yield folder
    server.close()


def connect(folder: Path) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(5)
    sock.connect(str(folder / "moltrex.sock"))
    return sock


def test_ping(served: Path) -> None:
    assert client.request(served, {"v": 1, "type": "ping"}) == {
        "v": 1, "type": "pong", "app": "moltrex", "version": "9.9",
    }  # fmt: skip


def test_show_brings_the_window_forward(served: Path, recorder: Recorder) -> None:
    assert client.request(served, {"v": 1, "type": "show"})["type"] == "shown"
    assert recorder.shown.is_set()
    token = {"v": 1, "type": "show", "activation_token": "kwin-4f2a_9"}
    assert client.request(served, token)["type"] == "shown"
    assert recorder.tokens == ["", "kwin-4f2a_9"]  # passed on for Wayland's focus rules


def test_open_adds_the_links_and_reports_the_ones_it_cant(served: Path, recorder: Recorder) -> None:
    reply = client.request(
        served, {"v": 1, "type": "open", "urls": ["https://a.test/x", "ftp://b"]}
    )
    assert reply == {
        "v": 1, "type": "opened", "added": ["job-0"],
        "failed": [{"url": "ftp://b", "message": "Moltrex can't download this kind of link."}],
    }  # fmt: skip
    assert recorder.opened == [("https://a.test/x", "ftp://b")]


def test_a_bad_request_gets_an_error_and_the_connection_stays_usable(served: Path) -> None:
    with connect(served) as sock:
        send(sock, {"v": 1, "type": "format_disk"})
        assert receive(sock) == {
            "v": 1,
            "type": "error",
            "code": "unsupported",
            "message": "unknown message type 'format_disk'",
        }
        send(sock, {"v": 1, "type": "ping"})
        reply = receive(sock)
        assert reply is not None and reply["type"] == "pong"


def test_a_bug_in_the_app_is_a_plain_error_not_a_dead_server(served: Path) -> None:
    reply = client.request(served, {"v": 1, "type": "open", "urls": ["boom"]})
    assert reply["type"] == "error" and "log" in reply["message"]
    assert client.request(served, {"v": 1, "type": "ping"})["type"] == "pong"


def test_an_oversized_frame_is_refused_before_it_is_read(served: Path) -> None:
    with connect(served) as sock:
        sock.sendall(struct.pack("<I", MAX_MESSAGE + 1))  # and no body at all
        reply = receive(sock)
        assert reply is not None and "too large" in reply["message"]
        assert sock.recv(1) == b""  # then it hangs up: the stream can't be trusted


def test_broken_json_gets_an_error_then_the_connection_closes(served: Path) -> None:
    with connect(served) as sock:
        sock.sendall(struct.pack("<I", 5) + b"{oops")
        reply = receive(sock)
        assert reply is not None and reply["type"] == "error"
        assert sock.recv(1) == b""


def test_garbage_never_takes_the_server_down(served: Path) -> None:
    rng = random.Random(35)
    for _ in range(150):
        with connect(served) as sock:
            garbage = rng.randbytes(rng.randrange(1, 200))
            try:
                sock.sendall(garbage)
                sock.shutdown(socket.SHUT_WR)
                while sock.recv(4096):
                    pass
            except OSError:
                pass  # the server hung up on us, as it should
    assert client.request(served, {"v": 1, "type": "ping"})["type"] == "pong"


def test_a_silent_client_is_dropped(
    isolated_runtime: Path, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_module, "IDLE_TIMEOUT", 0.2)
    folder = isolated_runtime / "moltrex"
    server = LocalServer(folder, Handlers(add=recorder.add, show=recorder.show, version="1"))
    server.start()
    try:
        with connect(folder) as sock:
            assert sock.recv(1) == b""  # closed by the server after 0.2 s of silence
    finally:
        server.close()


def test_the_socket_is_private_and_goes_away(isolated_runtime: Path, recorder: Recorder) -> None:
    folder = isolated_runtime / "moltrex"
    server = LocalServer(folder, Handlers(add=recorder.add, show=recorder.show, version="1"))
    server.start()
    assert folder.stat().st_mode & 0o777 == 0o700
    assert (folder / "moltrex.sock").stat().st_mode & 0o777 == 0o600
    server.close()
    assert not (folder / "moltrex.sock").exists()
    server.close()  # twice is harmless


def test_a_socket_left_by_a_crash_is_replaced(isolated_runtime: Path, recorder: Recorder) -> None:
    folder = isolated_runtime / "moltrex"
    folder.mkdir(mode=0o700)
    (folder / "moltrex.sock").write_text("left over", encoding="utf-8")
    server = LocalServer(folder, Handlers(add=recorder.add, show=recorder.show, version="1"))
    server.start()
    try:
        assert client.request(folder, {"v": 1, "type": "ping"})["type"] == "pong"
    finally:
        server.close()


def test_a_path_too_long_for_a_socket_is_a_clear_error(tmp_path: Path, recorder: Recorder) -> None:
    folder = tmp_path / ("x" * 120)
    server = LocalServer(folder, Handlers(add=recorder.add, show=recorder.show, version="1"))
    with pytest.raises(OSError, match="too long"):
        server.start()


def test_no_server_means_the_client_says_so(isolated_runtime: Path) -> None:
    with pytest.raises(OSError):
        client.request(isolated_runtime / "nobody", {"v": 1, "type": "ping"}, timeout=1)


def test_a_server_that_hangs_up_is_a_protocol_error(isolated_runtime: Path) -> None:
    path = isolated_runtime / "rude" / "moltrex.sock"
    path.parent.mkdir()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen()

    def hang_up() -> None:
        conn, _ = listener.accept()
        with conn:
            receive(conn)  # read the request (closing on unread data would be a reset), then
            # hang up without a word

    thread = threading.Thread(target=hang_up)
    thread.start()
    try:
        with pytest.raises(ProtocolError, match="without replying"):
            client.request(path.parent, {"v": 1, "type": "ping"}, timeout=5)
    finally:
        thread.join()
        listener.close()
