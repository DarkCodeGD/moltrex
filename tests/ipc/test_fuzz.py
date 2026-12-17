# SPDX-License-Identifier: GPL-3.0-or-later
"""Malformed messages never crash the host or the app (golden rule 5, Phase 3's "Done when").

Three layers, from thousands of messages a second to a few whole processes: the parser alone,
the app (its real socket, browser side, core and settings file) and the host between the two.
"Not crashed" means more than alive: no exception reaches a log or a thread, every reply is a
well-formed message, and the very next honest request is answered."""

from __future__ import annotations

import json
import logging
import os
import random
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from moltrex.app import open_core
from moltrex.browser.question import Answer, Question
from moltrex.browser.side import BrowserSide
from moltrex.core.api import CoreAPI
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.ipc import protocol
from moltrex.ipc.framing import ProtocolError, decode, encode, receive, send
from moltrex.ipc.server import Handlers, LocalServer, Opened
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from tests.fakes import FakeDownloader
from tests.ipc.fuzz import broken, broken_frame
from tests.ipc.sessions import FakeBrowser, hello, serve
from tests.ipc.test_protocol_doc import EXAMPLES, TO_APP
from tests.test_nmhost import FIREFOX_ARGV, start_host

WAIT = 10.0
#: How many times more seeds than usual: `MOLTREX_FUZZ=50 uv run pytest tests/ipc/test_fuzz.py`.
SOAK = int(os.environ.get("MOLTREX_FUZZ", "1"))


# --- the parser ------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(8 * SOAK))
def test_the_parser_only_ever_refuses(seed: int) -> None:
    """Whatever comes in, it's a request or a ProtocolError, and the refusal can be sent."""
    rng = random.Random(seed)
    taken = refused = 0
    for _ in range(2500):
        body = broken(rng, EXAMPLES)
        try:
            request = protocol.parse(decode(body))
        except ProtocolError as exc:
            encode(protocol.error_for(exc))
            refused += 1
        else:
            repr(request).encode("utf-8")  # nothing got in that can't be written down again
            taken += 1
    assert taken > 50 and refused > 1000  # both sides of every check were tried


def test_a_seed_always_makes_the_same_messages() -> None:
    """Or a failure couldn't be run again: nothing made earlier may leak into it."""
    first = [broken(random.Random(7), EXAMPLES) for _ in range(3)]
    for _ in range(500):
        broken(random.Random(8), EXAMPLES)
    assert [broken(random.Random(7), EXAMPLES) for _ in range(3)] == first


# --- the app -----------------------------------------------------------------------------------


#: What an extension sends, with more of what goes deepest.
TO_THE_APP: list[dict[str, Any]] = [
    json.loads(json.dumps(m).replace("https://", "fake://"))  # what the fake backend takes
    for m in EXAMPLES
    if m["type"] in TO_APP
]
TO_THE_APP += [m for m in TO_THE_APP if m["type"] in ("catch", "add")] * 5
ASK = {"when": "ask", "min_size": 0, "skip_types": [], "sites": []}


class EagerAsker:
    """A user who answers every question at once, so broken catches go on into the core."""

    def __init__(self) -> None:
        self.asked = 0

    def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
        self.asked += 1
        answered(Answer(moltrex=self.asked % 3 != 0, remember=self.asked % 5 == 0))

    def withdraw(self, key: str) -> None:
        del key


@pytest.fixture
def core(isolated_home: object) -> Iterator[CoreRunner]:
    del isolated_home
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"x" * 64)],
    )
    runner.start()
    yield runner
    runner.stop()


def connect(path: Path) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(WAIT)
    sock.connect(str(path))
    return sock


def answers(sock: socket.socket) -> bool:
    """Is an honest question answered here? False when the app hung up on the stream."""
    try:
        send(sock, {"v": 1, "type": "get_status", "id": 999_999})
        while (reply := receive(sock)) is not None:
            protocol.envelope(reply)
            assert reply.get("code") != "failed", reply  # a bug in the app, politely put
            if reply.get("re") == 999_999:
                return True
    except OSError:
        pass
    return False


@pytest.mark.linux
@pytest.mark.parametrize("seed", range(4 * SOAK))
def test_the_app_outlives_malformed_messages(
    seed: int,
    core: CoreRunner,
    isolated_runtime: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asker = EagerAsker()
    side = BrowserSide(core, asker=asker)
    server = LocalServer(
        isolated_runtime / "moltrex",
        Handlers(add=lambda _: Opened(), show=lambda _: None, version="9.9", browser=side),
    )
    server.start()
    rng = random.Random(seed)
    sock: socket.socket | None = None
    kept = 0
    try:
        with caplog.at_level(logging.WARNING):
            for turn in range(400):
                if sock is None:
                    sock = connect(server.path)
                    send(sock, hello(features=["open_page"]))
                if turn % 10 == 0:  # a broken message may still have changed the rules
                    send(sock, {"v": 1, "type": "set_rules", "id": 999_998, "changes": ASK})
                with suppress(OSError):
                    sock.sendall(broken_frame(rng, broken(rng, TO_THE_APP)))
                    if rng.random() < 0.05:
                        sock.shutdown(socket.SHUT_WR)  # gone in the middle of a message
                # A frame with a wrong length swallows what follows: that stream may end, or
                # wait for more. A fresh one must always work.
                sock.settimeout(0.5)
                try:
                    fine = answers(sock)
                except (TimeoutError, ProtocolError):
                    fine = False
                kept += fine
                if not fine:
                    sock.close()
                    sock = connect(server.path)
                    send(sock, hello(features=["open_page"]))
                    assert answers(sock)
        added = core.call(CoreAPI.list_jobs).result(WAIT)
    finally:
        if sock is not None:
            sock.close()
        server.close()
        side.stop()
    assert kept > 100  # many broken messages cost only themselves, not the session
    assert asker.asked > 1 and len(added) > 1  # and some went all the way in
    problems = [r.getMessage() for r in caplog.records if r.exc_info or r.levelno >= logging.ERROR]
    assert problems == []
    assert "Traceback" not in capsys.readouterr().err  # a connection's thread dies there


# --- the host ------------------------------------------------------------------------------------


@pytest.fixture
def browser() -> FakeBrowser:
    return FakeBrowser()


@pytest.mark.linux
def test_the_host_outlives_a_malformed_browser(
    isolated_runtime: Path, browser: FakeBrowser
) -> None:
    """Broken from the first byte, or after an honest hello. However it ends, it ends with an
    exit code, and everything it said to the browser is a whole, well-formed message."""
    folder = isolated_runtime / "moltrex"
    server = serve(folder, browser)
    rng = random.Random(59)
    try:
        for _ in range(60):
            port = start_host(folder, start_wait=0.1)
            with suppress(OSError):
                if rng.random() < 0.7:
                    port.send(hello())
                for _ in range(rng.randint(1, 12)):
                    port.to_host.write(broken_frame(rng, broken(rng, EXAMPLES)))
                port.to_host.flush()
            with suppress(OSError):
                port.close()
            while (message := port.receive()) is not None:
                protocol.envelope(message)
            assert port.ended() in (0, 1)
    finally:
        server.close()


@pytest.mark.linux
def test_the_host_outlives_a_malformed_app(isolated_runtime: Path) -> None:
    """Something else on the socket, or a Moltrex gone wrong: the browser never sees any of it."""
    folder = isolated_runtime / "moltrex"
    folder.mkdir(mode=0o700)
    rng = random.Random(60)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(folder / "moltrex.sock"))
    listener.listen()
    try:
        for _ in range(60):
            port = start_host(folder, start_wait=0.1)
            port.send(hello())
            app, _ = listener.accept()
            with app, suppress(OSError):
                for _ in range(rng.randint(1, 12)):
                    app.sendall(broken_frame(rng, broken(rng, EXAMPLES)))
            while (message := port.receive()) is not None:
                protocol.envelope(message)
            assert port.ended() == 0
    finally:
        listener.close()


@pytest.mark.linux
def test_the_real_host_process_stays_clean(isolated_runtime: Path, browser: FakeBrowser) -> None:
    """The same in whole processes: no traceback on stderr, nothing but frames on stdout."""
    server = serve(isolated_runtime / "moltrex", browser)
    env = {**os.environ, "XDG_RUNTIME_DIR": str(isolated_runtime)}
    rng = random.Random(61)
    try:
        for _ in range(8):
            frames = [broken_frame(rng, broken(rng, EXAMPLES)) for _ in range(20)]
            done = subprocess.run(  # noqa: S603 - our own interpreter and module
                [sys.executable, "-m", "moltrex.nmhost", *FIREFOX_ARGV],
                input=encode(hello()) + b"".join(frames),
                capture_output=True, env=env, timeout=30, check=False,
            )  # fmt: skip
            assert done.returncode == 0
            assert done.stderr == b"", done.stderr.decode()
            rest = done.stdout
            while rest:
                size = int.from_bytes(rest[:4], "little")
                protocol.envelope(json.loads(rest[4 : 4 + size]))
                rest = rest[4 + size :]
    finally:
        server.close()
