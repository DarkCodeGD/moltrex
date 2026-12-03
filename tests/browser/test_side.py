# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's side of browser sessions (D58, D59), with the real core, the real settings file and
the real socket: what a welcome says, rules read and changed through the app and pushed to every
other browser, and the toolbar popup's status."""

from __future__ import annotations

import socket
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from moltrex.app import open_core
from moltrex.browser.side import FEATURES, BrowserSide
from moltrex.core.api import CoreAPI
from moltrex.core.job import JobState
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.ipc.framing import receive, send
from moltrex.ipc.server import Handlers, LocalServer, Opened
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from tests.fakes import FakeDownloader, ThreadGate
from tests.ipc.sessions import hello

pytestmark = pytest.mark.linux  # AF_UNIX sockets (D35)

WAIT = 5.0


@pytest.fixture
def gate() -> ThreadGate:
    return ThreadGate()


@pytest.fixture
def core(gate: ThreadGate) -> Iterator[CoreRunner]:
    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    runner = open_core(
        settings_file,
        Settings(),
        backends=[FakeDownloader(b"x" * 64 * 1024, chunk=1024, gate=gate)],
    )
    runner.start()
    yield runner
    gate.set()
    runner.stop()


@pytest.fixture
def side(core: CoreRunner) -> Iterator[BrowserSide]:
    browser = BrowserSide(core)
    yield browser
    browser.stop()


@pytest.fixture
def server(isolated_runtime: Path, side: BrowserSide) -> Iterator[LocalServer]:
    handlers = Handlers(add=lambda _: Opened(), show=lambda _: None, version="9.9", browser=side)
    served = LocalServer(isolated_runtime / "moltrex", handlers)
    served.start()
    yield served
    served.close()


class Extension:
    """One browser's extension, through its host, as the app sees it."""

    def __init__(self, server: LocalServer) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(WAIT)
        self.sock.connect(str(server.path))
        send(self.sock, hello())
        welcome = receive(self.sock)
        assert welcome is not None
        self.welcome: dict[str, Any] = dict(welcome)
        self.ids = iter(range(2, 1000))

    def ask(self, kind: str, **fields: object) -> dict[str, Any]:
        ident = next(self.ids)
        send(self.sock, {"v": 1, "type": kind, "id": ident, **fields})
        reply = receive(self.sock)
        assert reply is not None and reply.get("re") == ident, reply
        return dict(reply)

    def next_message(self, timeout: float = WAIT) -> dict[str, Any] | None:
        self.sock.settimeout(timeout)
        try:
            message = receive(self.sock)
        except TimeoutError:
            return None
        finally:
            self.sock.settimeout(WAIT)
        return None if message is None else dict(message)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def extensions(server: LocalServer) -> Iterator[list[Extension]]:
    opened: list[Extension] = []
    yield opened
    for extension in opened:
        extension.close()


def connect(server: LocalServer, extensions: list[Extension]) -> Extension:
    extension = Extension(server)
    extensions.append(extension)
    return extension


def saved_browser_section() -> dict[str, Any]:
    with (paths.config_dir() / SETTINGS_FILE_NAME).open("rb") as f:
        return tomllib.load(f)["browser"]


# --- welcome and rules ---------------------------------------------------------------------------


def test_the_welcome_lists_only_what_this_moltrex_takes(
    server: LocalServer, extensions: list[Extension]
) -> None:
    welcome = connect(server, extensions).welcome
    assert welcome["features"] == list(FEATURES) == ["rules", "status"]
    assert welcome["rules"]["rev"] == 1
    assert welcome["rules"]["when"] == "ask"


def test_a_change_is_saved_answered_and_pushed_to_every_other_browser(
    server: LocalServer, extensions: list[Extension]
) -> None:
    firefox, brave = connect(server, extensions), connect(server, extensions)
    reply = firefox.ask(
        "set_rules", changes={"sites": [{"site": "lumen-linux.example", "mode": "always"}]}
    )
    assert reply["type"] == "rules"
    assert reply["rules"]["rev"] == 2
    assert reply["rules"]["sites"] == [{"site": "lumen-linux.example", "mode": "always"}]
    assert saved_browser_section()["always_sites"] == "lumen-linux.example"
    assert brave.next_message() == {"v": 1, "type": "rules", "rules": reply["rules"]}
    assert firefox.next_message(timeout=0.3) is None  # it had its answer: no echo
    assert brave.ask("get_rules")["rules"] == reply["rules"]


def test_a_refused_change_names_the_rule_and_saves_nothing(
    server: LocalServer, extensions: list[Extension]
) -> None:
    firefox = connect(server, extensions)
    reply = firefox.ask(
        "set_rules",
        changes={"when": "take", "sites": [{"site": "two words", "mode": "never"}]},
    )
    assert (reply["type"], reply["code"], reply["field"]) == ("error", "invalid", "sites")
    assert "two words isn't a website's name" in reply["message"]
    rules = firefox.ask("get_rules")["rules"]
    assert (rules["rev"], rules["when"]) == (1, "ask")


def test_a_change_made_in_moltrex_reaches_every_browser_once(
    core: CoreRunner, server: LocalServer, extensions: list[Extension]
) -> None:
    firefox, brave = connect(server, extensions), connect(server, extensions)
    core.call(CoreAPI.update_settings, {"browser": {"when": "leave"}}).result(WAIT)
    for extension in (firefox, brave):
        pushed = extension.next_message()
        assert pushed is not None and pushed["rules"]["when"] == "leave"
        assert pushed["rules"]["rev"] == 2
        assert extension.next_message(timeout=0.3) is None


def test_other_settings_changing_pushes_nothing(
    core: CoreRunner, server: LocalServer, extensions: list[Extension]
) -> None:
    firefox = connect(server, extensions)
    core.call(CoreAPI.update_settings, {"speed": {"limit_kib_per_s": 500}}).result(WAIT)
    assert firefox.next_message(timeout=0.5) is None
    assert firefox.ask("get_rules")["rules"]["rev"] == 1


def test_a_browser_that_left_is_not_pushed_to(
    core: CoreRunner, server: LocalServer, extensions: list[Extension]
) -> None:
    gone, staying = connect(server, extensions), connect(server, extensions)
    gone.close()
    core.call(CoreAPI.update_settings, {"browser": {"context_menu": False}}).result(WAIT)
    pushed = staying.next_message()
    assert pushed is not None and pushed["rules"]["context_menu"] is False


# --- status --------------------------------------------------------------------------------------


def test_status_shows_the_running_then_the_waiting_downloads(
    core: CoreRunner, server: LocalServer, extensions: list[Extension]
) -> None:
    core.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 1}}).result(WAIT)
    first = core.call(CoreAPI.add, "fake://h/Lumen-44.iso").result(WAIT)
    second = core.call(CoreAPI.add, "fake://h/model.gguf").result(WAIT)
    paused = core.call(CoreAPI.add, "fake://h/later.zip").result(WAIT)
    core.call(CoreAPI.pause, paused.id).result(WAIT)
    firefox = connect(server, extensions)
    status: dict[str, Any] = {}
    for _ in range(100):  # until the first one is running (it waits at the gate)
        status = firefox.ask("get_status")
        if status["downloads"] and status["downloads"][0]["state"] == "downloading":
            break
    assert [(d["id"], d["name"], d["state"]) for d in status["downloads"]] == [
        (first.id, "Lumen-44.iso", "downloading"),
        (second.id, "model.gguf", "waiting"),
    ]  # the paused one isn't listed
    waiting = status["downloads"][1]
    assert (waiting["speed"], waiting["eta"], waiting["done"]) == (0, None, 0)
    assert isinstance(status["speed"], int)


def test_status_is_empty_with_nothing_to_do(
    server: LocalServer, extensions: list[Extension]
) -> None:
    status = connect(server, extensions).ask("get_status")
    assert (status["speed"], status["downloads"]) == (0, [])


# --- what this Moltrex doesn't take yet, and failures ---------------------------------------


def test_a_catch_is_turned_away_until_moltrex_takes_them(
    server: LocalServer, extensions: list[Extension]
) -> None:
    reply = connect(server, extensions).ask(
        "catch", download={"url": "https://lumen-linux.example/f.iso"}
    )
    assert (reply["type"], reply["code"]) == ("error", "unsupported")
    assert reply["message"] == "This Moltrex doesn't take catch yet."


def test_a_bug_answers_failed_and_the_session_goes_on(
    server: LocalServer, extensions: list[Extension], monkeypatch: pytest.MonkeyPatch
) -> None:
    firefox = connect(server, extensions)

    async def broken(_self: CoreAPI) -> list[object]:
        raise RuntimeError("the queue fell over")

    monkeypatch.setattr(CoreAPI, "list_jobs", broken)
    reply = firefox.ask("get_status")
    assert (reply["type"], reply["code"]) == ("error", "failed")
    assert "the queue fell over" not in reply["message"]  # details stay in the log
    monkeypatch.undo()
    assert firefox.ask("get_status")["type"] == "status"


def test_every_core_state_has_a_wire_name() -> None:
    """Guards the state table: a core state without a wire name would be sent raw."""
    from moltrex.browser.side import _STATES  # pyright: ignore[reportPrivateUsage]

    assert set(_STATES) == set(JobState)
