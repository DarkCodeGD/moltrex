# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for the app's browser side (`ipc.server.Browser`), shared by the session tests
and the host stub's tests."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path

from moltrex.ipc import protocol
from moltrex.ipc.server import Handlers, LocalServer, Opened, Session

RULES: dict[str, object] = {
    "rev": 3, "when": "ask", "min_size": 1048576, "skip_types": ["pdf"],
    "sites": [{"site": "a.test", "mode": "always"}], "bypass_key": "alt",
    "context_menu": True, "private_windows": False,
}  # fmt: skip


class FakeBrowser:
    """Answers `get_status` at once and holds every `catch` until `answer()`, so tests can
    see replies arrive late and out of order."""

    def __init__(self) -> None:
        self.sessions: list[Session] = []
        self.received: list[protocol.Request] = []
        self.held: dict[int, Session] = {}
        self.closed = threading.Event()
        self.got = threading.Condition()

    def welcome(self, session: Session) -> Mapping[str, object]:
        self.sessions.append(session)
        return {"features": ["catch", "status", "rules"], "rules": RULES}

    def receive(self, session: Session, request: protocol.Request) -> None:
        with self.got:
            self.received.append(request)
            self.got.notify_all()
        match request:
            case protocol.GetStatus(id=re):
                session.reply(re, "status", speed=0, downloads=[])
            case protocol.Catch(id=re):
                self.held[re] = session
            case protocol.GetRules():
                raise RuntimeError("a bug in the app")
            case _:
                pass

    def answer(self, catch_id: int) -> None:
        self.held.pop(catch_id).reply(
            catch_id, "caught", decision="browser", reason="user", rules_rev=3
        )

    def wait_for(self, kind: type, timeout: float = 5.0) -> protocol.Request:
        with self.got:
            assert self.got.wait_for(
                lambda: any(isinstance(r, kind) for r in self.received), timeout
            ), f"no {kind.__name__} arrived"
            return next(r for r in self.received if isinstance(r, kind))

    def close(self, session: Session) -> None:
        self.closed.set()


def serve(folder: Path, browser: FakeBrowser | None) -> LocalServer:
    handlers = Handlers(
        add=lambda urls: Opened(added=[f"job-{i}" for i, _ in enumerate(urls)]),
        show=lambda token: None,
        version="9.9",
        browser=browser,
    )
    server = LocalServer(folder, handlers)
    server.start()
    return server


def hello(**fields: object) -> dict[str, object]:
    return {
        "v": 1, "type": "hello", "id": 1, "accepts": [1], "client": "moltrex-extension",
        "client_version": "0.1.0", "browser": "firefox", **fields,
    }  # fmt: skip
