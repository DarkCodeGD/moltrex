# SPDX-License-Identifier: GPL-3.0-or-later
"""The composition root wires the REAL pieces: SQLite queue, settings.toml, the core thread."""

from __future__ import annotations

import logging
import socket
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from moltrex import app
from moltrex.__main__ import main
from moltrex.app import ShowRelay, forward, open_core, run, serve_local
from moltrex.browser.question import Answer, Asker, Question
from moltrex.core.api import CoreAPI
from moltrex.core.events import CoreEvent, JobChanged
from moltrex.core.job import JobState
from moltrex.core.settings import Settings
from moltrex.ipc.framing import receive, send
from moltrex.ipc.server import Handlers, LocalServer, Opened, socket_path
from moltrex.platform import instance, native_messaging, paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.store.sqlite import QUEUE_FILE_NAME
from tests.fakes import FakeDownloader
from tests.ipc.sessions import hello

PAYLOAD = b"moltrex" * 1000
WAIT = 5.0


def no_window(_core: object, _on_show: object, **_hooks: object) -> int:
    """Stands in for the Qt window: the app's wiring without a screen."""
    return 0


def test_queue_and_settings_survive_an_app_restart() -> None:
    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    core = open_core(settings_file, Settings(), backends=[FakeDownloader(PAYLOAD)])
    core.start()
    finished = threading.Event()

    def on_event(event: CoreEvent) -> None:
        if isinstance(event, JobChanged) and event.job.state is JobState.DONE:
            finished.set()

    core.api.subscribe(on_event)
    try:
        job = core.call(CoreAPI.add, "fake://h/keep", filename="keep.bin").result(WAIT)
        core.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 5}}).result(WAIT)
        assert finished.wait(WAIT)
    finally:
        core.stop()

    assert (paths.downloads_dir() / "Other" / "keep.bin").read_bytes() == PAYLOAD  # sorted (D30)
    reloaded, problems = settings_file.load()
    assert problems == [] and reloaded.downloads.max_simultaneous == 5

    again = open_core(settings_file, reloaded, backends=[FakeDownloader(PAYLOAD)])
    again.start()
    try:
        jobs = again.call(CoreAPI.list_jobs).result(WAIT)
        assert [(j.id, j.state, j.filename) for j in jobs] == [(job.id, JobState.DONE, "keep.bin")]
    finally:
        again.stop()


def test_run_creates_the_queue_and_exits_cleanly() -> None:
    assert run(window=no_window) == 0
    assert (paths.data_dir() / QUEUE_FILE_NAME).exists()


def test_run_refuses_a_queue_from_a_newer_moltrex() -> None:
    db = paths.data_dir() / QUEUE_FILE_NAME
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    assert run(window=no_window) == 1
    with sqlite3.connect(db) as check:
        assert check.execute("PRAGMA user_version").fetchone() == (999,)  # untouched


# --- one Moltrex per session (D35) ----------------------------------------------------------------


@pytest.mark.linux
def test_a_second_launch_hands_its_links_to_the_running_moltrex(
    capsys: pytest.CaptureFixture[str],
) -> None:
    core = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME), Settings(),
        backends=[FakeDownloader(PAYLOAD)],
    )  # fmt: skip
    core.start()
    lock = instance.acquire(paths.runtime_dir())
    assert lock is not None  # this test is the "running Moltrex"
    shown = threading.Event()
    server = serve_local(core, show=lambda _token: shown.set())
    assert server is not None
    try:
        assert run(urls=["fake://h/a.bin", "nope://x"]) == 1  # one of the two was refused
        jobs = core.call(CoreAPI.list_jobs).result(WAIT)
        assert [j.url for j in jobs] == ["fake://h/a.bin"]
        assert "nope://x" in capsys.readouterr().err
        assert run() == 0  # no links: "show yourself"
        assert shown.is_set()
    finally:
        server.close()
        lock.release()
        core.stop()


def test_a_running_moltrex_that_never_answers_is_reported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lock = instance.acquire(paths.runtime_dir())  # holds the lock, serves nothing
    assert lock is not None
    try:
        assert forward(["https://a.test/x"], wait=0.3) == 1
    finally:
        lock.release()
    assert "didn't answer" in capsys.readouterr().err


def test_a_first_launch_with_links_queues_them_or_says_why_not(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run(urls=["nope://x"], window=no_window) == 0  # the app itself ran fine
    assert "nope://x" in capsys.readouterr().err
    again = instance.acquire(paths.runtime_dir())
    assert again is not None  # and it let go of the lock
    again.release()


def test_the_command_line_passes_links_through(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(*, debug: bool, urls: list[str], background: bool) -> int:
        seen.update(debug=debug, urls=urls, background=background)
        return 7

    monkeypatch.setattr(app, "run", fake_run)
    assert main(["--debug", "https://a.test/1", "https://b.test/2"]) == 7
    assert seen == {
        "debug": True,
        "urls": ["https://a.test/1", "https://b.test/2"],
        "background": False,
    }
    assert main(["--background"]) == 7  # how a login start runs (platform/autostart.py)
    assert seen == {"debug": False, "urls": [], "background": True}


@pytest.mark.parametrize("background", [False, True])
def test_a_login_start_reaches_the_window_as_background(
    monkeypatch: pytest.MonkeyPatch, background: bool
) -> None:
    import moltrex.ui.window

    seen: list[bool] = []

    def fake_window(_core: object, _on_show: object, *, background: bool, **_hooks: object) -> int:
        seen.append(background)
        return 0

    monkeypatch.setattr(moltrex.ui.window, "run_window", fake_window)
    assert run(background=background) == 0
    assert seen == [background]


def test_show_requests_wait_for_the_window(caplog: pytest.LogCaptureFixture) -> None:
    relay = ShowRelay()
    with caplog.at_level(logging.INFO):
        relay()  # no window yet: only noted
    assert "before it's up" in caplog.text
    shown: list[str] = []
    relay.set(shown.append)
    relay()
    relay("token-1")
    relay.set(None)
    relay("token-2")
    assert shown == ["", "token-1"]


@pytest.mark.linux
def test_a_second_launch_reaches_the_open_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end through the real socket: `moltrex` run again brings the window forward."""
    raised = threading.Event()
    tokens: list[str] = []

    def come_forward(activation_token: str) -> None:
        tokens.append(activation_token)
        raised.set()

    def window(
        _core: object, on_show: Callable[[Callable[[str], None] | None], None], **_hooks: object
    ) -> int:
        on_show(come_forward)
        try:
            return forward((), wait=WAIT)  # the "second launch", while the window is up
        finally:
            on_show(None)

    monkeypatch.setenv("XDG_ACTIVATION_TOKEN", "from-the-launcher")  # as Plasma would
    assert run(window=window) == 0
    assert raised.is_set()
    assert tokens == ["from-the-launcher"]


@pytest.mark.linux
def test_a_background_second_launch_never_brings_the_window_up() -> None:
    """Two browsers' hosts may start `moltrex --background` at the same moment (D59): the one
    that loses the instance lock only checks Moltrex is there."""
    shown = threading.Event()
    server = LocalServer(
        paths.runtime_dir(),
        Handlers(add=lambda urls: Opened(), show=lambda token: shown.set(), version="9.9"),
    )
    server.start()
    try:
        assert forward((), wait=WAIT, background=True) == 0
        assert not shown.is_set()
    finally:
        server.close()


@pytest.mark.linux
def test_the_window_gets_a_connection_check_that_sees_open_sessions() -> None:
    """Settings → Browser's check (D68), wired by the composition root: Firefox has run here,
    its extension is talking to Moltrex, and the check says both. Without the browser helper
    installed (as in a source checkout's tests), it says that instead."""
    (Path.home() / ".mozilla" / "firefox").mkdir(parents=True)
    results: list[object] = []

    def window(_core: object, _on_show: object, *, browser_check: object, **_hooks: object) -> int:
        assert callable(browser_check)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(WAIT)
            sock.connect(str(socket_path(paths.runtime_dir())))
            send(sock, hello())
            assert receive(sock) is not None  # the welcome: the session is open
            results.append(browser_check())
        return 0

    assert run(window=window) == 0
    (result,) = results
    if native_messaging.host_executable() is None:
        assert result is None
        return
    assert isinstance(result, list)
    (firefox,) = [r for r in result if r.key == "firefox"]
    assert firefox.connected and firefox.state is native_messaging.State.READY


@pytest.mark.linux
def test_the_running_app_serves_browser_sessions_with_its_rules() -> None:
    """The composition root wires the browser side (D58, D59): a browser's hello on the real
    app's socket gets the rules from the real settings, and a change it makes is saved."""
    answers: list[dict[str, object]] = []

    def window(_core: object, _on_show: object, **_hooks: object) -> int:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(WAIT)
            sock.connect(str(socket_path(paths.runtime_dir())))
            send(sock, hello())
            send(sock, {"v": 1, "type": "set_rules", "id": 2, "changes": {"when": "take"}})
            for _ in range(2):
                message = receive(sock)
                assert message is not None
                answers.append(dict(message))
        return 0

    assert run(window=window) == 0
    welcome, changed = answers
    assert welcome["type"] == "welcome" and welcome["features"] == [
        "catch",
        "add",
        "rules",
        "status",
    ]
    assert changed["type"] == "rules" and changed["re"] == 2
    reloaded, _ = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME).load()
    assert reloaded.browser.when == "take"


@pytest.mark.linux  # AF_UNIX sockets (D35)
def test_a_catch_is_asked_through_the_window_the_app_lent_it() -> None:
    """The composition root lends the window's question window to the browser side (D57),
    and takes it back when the window goes: a catch after that is the browser's at once."""
    asked: list[Question] = []
    replies: list[dict[str, object]] = []

    class QuestionWindow:
        def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
            asked.append(question)
            answered(Answer(moltrex=False))  # the user says no straight away

        def withdraw(self, key: str) -> None:
            del key

    def catch(sock: socket.socket, ident: int) -> None:
        download = {"url": "https://lumen-linux.example/f.iso", "size": 2_400_000_000}
        send(sock, {"v": 1, "type": "catch", "id": ident, "download": download})
        reply = receive(sock)
        assert reply is not None
        replies.append(dict(reply))

    def window(
        _core: object,
        _on_show: object,
        *,
        on_asker: Callable[[Asker | None], None],
        **_hooks: object,
    ) -> int:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(WAIT)
            sock.connect(str(socket_path(paths.runtime_dir())))
            send(sock, hello())
            assert receive(sock) is not None  # welcome
            on_asker(QuestionWindow())
            catch(sock, 2)
            on_asker(None)  # the window is going
            catch(sock, 3)
        return 0

    assert run(window=window) == 0
    assert [q.site for q in asked] == ["lumen-linux.example"]  # asked once, while it was lent
    assert [(r["re"], r["decision"], r["reason"]) for r in replies] == [
        (2, "browser", "user"),
        (3, "browser", "user"),
    ]


@pytest.mark.linux  # AF_UNIX sockets (D35)
@pytest.mark.parametrize("comes_up", [True, False])
def test_a_catch_that_started_moltrex_is_asked_once_the_window_is_up(comes_up: bool) -> None:
    """A click in the browser starts Moltrex and hands the download over before the window is
    up. It waits and is then asked; it used to go straight back to the browser (D76). If the
    window can't be built, the browser gets it back instead of waiting for nobody."""

    class QuestionWindow:
        def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
            del question
            answered(Answer(moltrex=True))

        def withdraw(self, key: str) -> None:
            del key

    replies: list[dict[str, object] | None] = []
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

    def window(
        _core: object,
        _on_show: object,
        *,
        on_asker: Callable[[Asker | None], None],
        **_hooks: object,
    ) -> int:
        sock.settimeout(WAIT)
        sock.connect(str(socket_path(paths.runtime_dir())))
        send(sock, hello())
        assert receive(sock) is not None  # welcome
        download = {"url": "http://127.0.0.1:9/f.iso", "size": 2_400_000_000}
        send(sock, {"v": 1, "type": "catch", "id": 2, "download": download})
        sock.settimeout(0.3)
        with pytest.raises(TimeoutError):  # no answer while the window is still being built
            sock.recv(1, socket.MSG_PEEK)
        sock.settimeout(WAIT)
        if not comes_up:
            return 1
        on_asker(QuestionWindow())
        reply = receive(sock)
        replies.append(None if reply is None else dict(reply))
        on_asker(None)
        return 0

    with sock:
        assert run(window=window) == (0 if comes_up else 1)
        if comes_up:
            assert replies[0] is not None and replies[0]["decision"] == "moltrex"
        else:  # "browser", or the session simply ends: either way the browser resumes its copy
            last = receive(sock)
            assert last is None or last["decision"] == "browser"
