# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's side of browser sessions (D57, D58, D59), with the real core, the real settings
file and the real socket: what a welcome says, rules read and changed through the app and pushed
to every other browser, the toolbar popup's status, and catching a download from the browser
(with a stand-in for the question window)."""

from __future__ import annotations

import socket
import threading
import time
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from moltrex.app import open_core
from moltrex.browser.question import Answer, Question
from moltrex.browser.side import FEATURES, PRIVATE_LEFT, BrowserSide
from moltrex.core.api import CoreAPI
from moltrex.core.failures import ErrorKind
from moltrex.core.job import Job, JobState, RequestInfo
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
def backend(gate: ThreadGate) -> FakeDownloader:
    return FakeDownloader(b"x" * 64 * 1024, chunk=1024, gate=gate)


@pytest.fixture
def core(gate: ThreadGate, backend: FakeDownloader) -> Iterator[CoreRunner]:
    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    runner = open_core(settings_file, Settings(), backends=[backend])
    runner.start()
    yield runner
    gate.set()
    runner.stop()


class FakeAsker:
    """The question window, as the browser side sees it (`browser.question.Asker`)."""

    def __init__(self) -> None:
        self.questions: list[Question] = []
        self.withdrawn: list[str] = []
        self._answer: dict[str, Callable[[Answer], None]] = {}
        self._changed = threading.Condition()

    def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
        with self._changed:
            self.questions.append(question)
            self._answer[question.key] = answered
            self._changed.notify_all()

    def withdraw(self, key: str) -> None:
        with self._changed:
            self.withdrawn.append(key)
            self._changed.notify_all()

    def wait_for_question(self, count: int = 1) -> Question:
        with self._changed:
            assert self._changed.wait_for(lambda: len(self.questions) >= count, WAIT)
            return self.questions[count - 1]

    def wait_for_withdrawn(self, key: str) -> None:
        with self._changed:
            assert self._changed.wait_for(lambda: key in self.withdrawn, WAIT)

    def answer(self, question: Question, answer: Answer) -> None:
        """As the user would, from another thread (the Qt one)."""
        threading.Thread(target=self._answer[question.key], args=(answer,)).start()


@pytest.fixture
def asker() -> FakeAsker:
    return FakeAsker()


@pytest.fixture
def side(core: CoreRunner, asker: FakeAsker) -> Iterator[BrowserSide]:
    browser = BrowserSide(core, asker=asker)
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

    def __init__(
        self, server: LocalServer, browser: str = "firefox", features: list[str] | None = None
    ) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(WAIT)
        self.sock.connect(str(server.path))
        send(self.sock, hello(browser=browser, features=features or []))
        welcome = receive(self.sock)
        assert welcome is not None
        self.welcome: dict[str, Any] = dict(welcome)
        self.ids = iter(range(2, 1000))

    def ask(self, kind: str, **fields: object) -> dict[str, Any]:
        return self.reply_to(self.send(kind, **fields))

    def send(self, kind: str, **fields: object) -> int:
        ident = next(self.ids)
        send(self.sock, {"v": 1, "type": kind, "id": ident, **fields})
        return ident

    def reply_to(self, ident: int) -> dict[str, Any]:
        """The next message, which must be the reply to request `ident`."""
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


def connect(
    server: LocalServer, extensions: list[Extension], browser: str = "firefox"
) -> Extension:
    extension = Extension(server, browser)
    extensions.append(extension)
    return extension


def saved_browser_section() -> dict[str, Any]:
    with (paths.config_dir() / SETTINGS_FILE_NAME).open("rb") as f:
        return tomllib.load(f)["browser"]


# --- welcome and rules ---------------------------------------------------------------------------


def test_it_knows_which_browsers_are_talking_to_it_now(
    server: LocalServer, side: BrowserSide, extensions: list[Extension]
) -> None:
    """For Settings → Browser's connection check (D68)."""
    assert side.open_families() == set()
    firefox = connect(server, extensions)
    connect(server, extensions, browser="chromium")
    assert side.open_families() == {"firefox", "chromium"}
    firefox.close()
    deadline = time.monotonic() + WAIT
    while side.open_families() != {"chromium"} and time.monotonic() < deadline:
        time.sleep(0.02)
    assert side.open_families() == {"chromium"}


def test_the_welcome_lists_only_what_this_moltrex_takes(
    server: LocalServer, extensions: list[Extension]
) -> None:
    welcome = connect(server, extensions).welcome
    assert welcome["features"] == list(FEATURES) == ["catch", "add", "rules", "status"]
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


# --- catching a download (D57) -------------------------------------------------------------------


def _cookie(name: str, value: str, domain: str, *, host_only: bool) -> dict[str, object]:
    return {
        "name": name, "value": value, "domain": domain, "path": "/", "secure": False,
        "http_only": True, "host_only": host_only, "expires": None,
    }  # fmt: skip


ISO = {
    "url": "fake://lumen-linux.example/get/Lumen-KDE-Live-x86_64-44.iso",
    "final_url": "fake://mirror.lumen-linux.example/44/Lumen-KDE-Live-x86_64-44.iso",
    "referrer": "https://lumen-linux.example/download",
    "page_url": "https://lumen-linux.example/download",
    "filename": "Lumen-KDE-Live-x86_64-44.iso",
    "size": 2_400_000_000,
    "cookies": [
        _cookie("session", "s3cret", "lumen-linux.example", host_only=True),
        _cookie("cdn", "t0ken", ".lumen-linux.example", host_only=False),
        _cookie("tracker", "elsewhere", "ads.example", host_only=True),
    ],
    "headers": {"user-agent": "Firefox/161.0", "accept-language": "en-GB", "cookie": "a=b"},
}


def test_a_catch_is_asked_about_then_downloaded_with_its_cookies_and_request(
    server: LocalServer,
    extensions: list[Extension],
    asker: FakeAsker,
    backend: FakeDownloader,
    core: CoreRunner,
) -> None:
    firefox = connect(server, extensions)
    catch = firefox.send("catch", download=ISO)
    question = asker.wait_for_question()
    assert question.filename == "Lumen-KDE-Live-x86_64-44.iso"
    assert question.size == 2_400_000_000
    assert (question.site, question.browser) == ("lumen-linux.example", "firefox")
    assert question.url == ISO["final_url"]
    asker.answer(question, Answer(moltrex=True))

    reply = firefox.reply_to(catch)
    assert (reply["type"], reply["decision"], reply["rules_rev"]) == ("caught", "moltrex", 1)
    job = core.call(CoreAPI.get, reply["job"]).result(WAIT)
    assert job.url == ISO["final_url"]  # the file itself: `url` may be the page before it
    assert job.filename == "Lumen-KDE-Live-x86_64-44.iso"
    assert job.request.referrer == "https://lumen-linux.example/download"
    assert job.request.user_agent == "Firefox/161.0"
    assert job.request.headers == (("Accept-Language", "en-GB"),)  # never the raw cookie header
    task = _wait_for_task(backend)
    assert [(c.name, c.host_only) for c in task.cookies] == [("session", True), ("cdn", False)]


def test_the_answer_s_folder_and_category_are_where_it_goes(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker, core: CoreRunner,
    tmp_path: Path,
) -> None:  # fmt: skip
    firefox = connect(server, extensions)
    first = firefox.send("catch", download=ISO)
    asker.answer(asker.wait_for_question(), Answer(moltrex=True, category="videos"))
    in_videos = core.call(CoreAPI.get, firefox.reply_to(first)["job"]).result(WAIT)
    assert in_videos.target_dir is not None and Path(in_videos.target_dir).name == "Videos"
    second = firefox.send("catch", download=ISO)
    asker.answer(asker.wait_for_question(2), Answer(moltrex=True, folder=str(tmp_path)))
    picked = core.call(CoreAPI.get, firefox.reply_to(second)["job"]).result(WAIT)
    assert picked.target_dir == str(tmp_path) and not picked.organise


def test_no_leaves_it_to_the_browser(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker, core: CoreRunner
) -> None:
    firefox = connect(server, extensions)
    catch = firefox.send("catch", download=ISO)
    asker.answer(asker.wait_for_question(), Answer(moltrex=False))
    reply = firefox.reply_to(catch)
    assert (reply["decision"], reply["reason"]) == ("browser", "user")
    assert core.call(CoreAPI.list_jobs).result(WAIT) == []


@pytest.mark.parametrize(("moltrex", "saved_in"), [(True, "always_sites"), (False, "never_sites")])
def test_do_the_same_from_now_on_becomes_a_site_rule_every_browser_hears_of(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker, moltrex: bool,
    saved_in: str,
) -> None:  # fmt: skip
    firefox, brave = connect(server, extensions), connect(server, extensions)
    catch = firefox.send("catch", download=ISO)
    asker.answer(asker.wait_for_question(), Answer(moltrex=moltrex, remember=True))
    pushed = firefox.next_message()  # the new rules first, then the answer that made them
    assert pushed is not None and pushed["type"] == "rules" and "re" not in pushed
    mode = "always" if moltrex else "never"
    assert pushed["rules"]["sites"] == [{"site": "lumen-linux.example", "mode": mode}]
    reply = firefox.reply_to(catch)
    assert reply["rules_rev"] == pushed["rules"]["rev"] == 2
    other = brave.next_message()
    assert other is not None and other["rules"]["rev"] == 2
    assert saved_browser_section()[saved_in] == "lumen-linux.example"


def test_a_site_no_rule_can_hold_still_gets_its_answer(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker
) -> None:
    """A home server's name with an underscore: the download goes on, only the rule doesn't."""
    firefox = connect(server, extensions)
    catch = firefox.send("catch", download={"url": "fake://my_nas/film.mkv"})
    asker.answer(asker.wait_for_question(), Answer(moltrex=True, remember=True))
    assert firefox.reply_to(catch)["decision"] == "moltrex"
    assert firefox.ask("get_rules")["rules"]["sites"] == []


def test_the_app_judges_again_with_its_own_rules(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker, core: CoreRunner
) -> None:
    """The extension's copy may be a moment old (D58): the app's rules decide."""
    firefox = connect(server, extensions)
    small = firefox.ask("catch", download={**ISO, "size": 10})
    assert (small["decision"], small["reason"]) == ("browser", "rule")
    core.call(CoreAPI.update_settings, {"browser": {"when": "take"}}).result(WAIT)
    assert firefox.next_message() is not None  # the pushed rules
    taken = firefox.ask("catch", download=ISO)
    assert taken["decision"] == "moltrex" and taken["rules_rev"] == 2
    assert asker.questions == []  # nobody was asked either time


def test_a_link_moltrex_cant_fetch_is_left_without_asking(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker
) -> None:
    reply = connect(server, extensions).ask(
        "catch", download={**ISO, "final_url": "https://lumen-linux.example/f.iso"}
    )  # the address Moltrex would download (D65)
    assert (reply["decision"], reply["reason"]) == ("browser", "unsupported")
    assert asker.questions == []


# --- adding links on purpose: the right-click menu (D69) -----------------------------------------


def test_a_link_sent_on_purpose_is_added_without_asking_whatever_the_rules(
    server: LocalServer,
    extensions: list[Extension],
    asker: FakeAsker,
    backend: FakeDownloader,
    core: CoreRunner,
) -> None:
    """The user chose "Download link with Moltrex": a Never site or "leave" doesn't apply."""
    firefox = connect(server, extensions)
    rules = firefox.ask("set_rules", changes={"when": "leave", "sites": [
        {"site": "lumen-linux.example", "mode": "never"}]})  # fmt: skip
    assert rules["type"] == "rules" and rules["rules"]["when"] == "leave"
    link = {**ISO, "final_url": None, "filename": None, "size": None}
    reply = firefox.ask("add", downloads=[link])
    assert reply["type"] == "added" and reply["failed"] == []
    [job_id] = reply["added"]
    job = core.call(CoreAPI.get, job_id).result(WAIT)
    assert job.url == ISO["url"]
    assert job.request.referrer == "https://lumen-linux.example/download"
    task = _wait_for_task(backend)
    assert [c.name for c in task.cookies] == ["session", "cdn"]  # never the other site's
    assert asker.questions == []


def test_a_private_window_s_link_stays_in_the_browser_unless_moltrex_takes_those(
    server: LocalServer, extensions: list[Extension], core: CoreRunner
) -> None:
    firefox = connect(server, extensions)
    private = {**ISO, "private": True}
    refused = firefox.ask("add", downloads=[private])
    assert refused["added"] == []
    assert refused["failed"] == [{"url": ISO["final_url"], "message": PRIVATE_LEFT}]
    assert core.call(CoreAPI.list_jobs).result(WAIT) == []  # nothing of it reached Moltrex
    firefox.ask("set_rules", changes={"private_windows": True})
    taken = firefox.ask("add", downloads=[private])
    assert len(taken["added"]) == 1, taken["failed"]


def test_each_link_is_added_or_refused_on_its_own(
    server: LocalServer, extensions: list[Extension]
) -> None:
    reply = connect(server, extensions).ask(
        "add", downloads=[ISO, {**ISO, "url": "https://x.example/a.iso", "final_url": None}]
    )
    assert len(reply["added"]) == 1
    [failed] = reply["failed"]
    assert failed["url"] == "https://x.example/a.iso"
    assert failed["message"]  # the core's reason, in plain words


def test_a_withdrawn_catch_closes_its_question_and_a_late_answer_does_nothing(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker, core: CoreRunner
) -> None:
    firefox = connect(server, extensions)
    catch = firefox.send("catch", download=ISO)
    question = asker.wait_for_question()
    send(firefox.sock, {"v": 1, "type": "withdraw", "catch": catch})
    reply = firefox.reply_to(catch)
    assert (reply["decision"], reply["reason"]) == ("browser", "withdrawn")
    asker.wait_for_withdrawn(question.key)
    asker.answer(question, Answer(moltrex=True))  # the user clicked just as it went
    send(firefox.sock, {"v": 1, "type": "withdraw", "catch": catch})  # and again: ignored
    assert firefox.next_message(timeout=0.5) is None  # no second answer
    assert core.call(CoreAPI.list_jobs).result(WAIT) == []


def test_a_browser_that_leaves_takes_its_questions_with_it(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker
) -> None:
    firefox, brave = connect(server, extensions), connect(server, extensions)
    firefox.send("catch", download=ISO)
    leaving = asker.wait_for_question()  # one at a time: the two sessions' order isn't fixed
    brave.send("catch", download=ISO)
    staying = asker.wait_for_question(2)
    assert leaving.key != staying.key  # same catch id, different sessions
    firefox.close()
    asker.wait_for_withdrawn(leaving.key)
    assert staying.key not in asker.withdrawn


def test_with_no_window_to_ask_the_browser_keeps_it(
    isolated_runtime: Path, core: CoreRunner, extensions: list[Extension]
) -> None:
    lone = BrowserSide(core)  # nobody lent it an asker: a headless start
    handlers = Handlers(add=lambda _: Opened(), show=lambda _: None, version="9.9", browser=lone)
    served = LocalServer(isolated_runtime / "moltrex", handlers)
    served.start()
    try:
        reply = connect(served, extensions).ask("catch", download=ISO)
        assert (reply["decision"], reply["reason"]) == ("browser", "user")
    finally:
        for extension in extensions:
            extension.close()
        extensions.clear()
        served.close()
        lone.stop()


def test_a_bug_while_catching_still_answers(
    server: LocalServer, extensions: list[Extension], asker: FakeAsker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    def broken(_question: Question, _answered: object) -> None:
        raise RuntimeError("the window fell over")

    monkeypatch.setattr(asker, "ask", broken)
    reply = connect(server, extensions).ask("catch", download=ISO)
    assert (reply["decision"], reply["reason"]) == ("browser", "failed")


# --- a new link for an expired one (D73) ---------------------------------------------------------

SIZE = 64 * 1024  # the fake file's
AGAIN = {
    **ISO, "size": SIZE, "filename": "Lumen-KDE-Live-x86_64-44(1).iso",
    "final_url": "fake://mirror.lumen-linux.example/44/Lumen-KDE-Live-x86_64-44.iso?signed=new",
    "cookies": [_cookie("session", "fresh", "lumen-linux.example", host_only=True)],
}  # fmt: skip


@pytest.fixture
def expired(
    server: LocalServer, core: CoreRunner, backend: FakeDownloader, gate: ThreadGate
) -> Job:
    """A download whose link expired after 2 KiB of it."""
    del server  # listening first: the browser side has to see the job's events
    backend.fail_at, backend.retryable = 2048, False
    backend.fail_kind = ErrorKind.LINK_EXPIRED
    gate.set()
    request = RequestInfo(page="https://lumen-linux.example/download", user_agent="X Firefox/161.0")
    job = core.call(
        CoreAPI.add, ISO["final_url"], filename=str(ISO["filename"]), request=request
    ).result(WAIT)
    return wait_for_state(core, job.id, JobState.FAILED)


def wait_for_state(core: CoreRunner, job_id: str, state: JobState) -> Job:
    deadline = time.monotonic() + WAIT
    while (job := core.call(CoreAPI.get, job_id).result(WAIT)).state is not state:
        assert time.monotonic() < deadline, f"still {job.state}"
        time.sleep(0.01)
    return job


def opener(server: LocalServer, extensions: list[Extension], browser: str = "firefox") -> Extension:
    """An extension that can open a page."""
    extension = Extension(server, browser, features=["open_page"])
    extensions.append(extension)
    return extension


def test_a_new_link_opens_the_page_and_the_next_click_continues_the_download(
    server: LocalServer,
    side: BrowserSide,
    extensions: list[Extension],
    asker: FakeAsker,
    backend: FakeDownloader,
    core: CoreRunner,
    expired: Job,
) -> None:
    firefox = opener(server, extensions)
    opening = side.new_link(expired)
    request = firefox.next_message()
    assert request is not None
    assert (request["type"], request["job"]) == ("open_page", expired.id)
    assert request["url"] == "https://lumen-linux.example/download"
    send(firefox.sock, {"v": 1, "type": "page_opened", "re": request["id"], "ok": True})
    assert opening.result(WAIT) is True

    # Whatever the rules say: the user asked for exactly this file.
    firefox.ask("set_rules", changes={"when": "leave"})
    reply = firefox.ask("catch", download=AGAIN)
    assert (reply["decision"], reply["job"]) == ("moltrex", expired.id)
    done = wait_for_state(core, expired.id, JobState.DONE)
    assert done.url == AGAIN["final_url"]
    assert backend.bytes_served == SIZE  # it went on from 2 KiB: nothing twice
    assert [c.value for c in backend.tasks[-1].cookies] == ["fresh"]
    assert asker.questions == []
    assert len(core.call(CoreAPI.list_jobs).result(WAIT)) == 1  # no second download

    # It has its link: the same click now is a download like any other.
    reply = firefox.ask("catch", download=AGAIN)
    assert (reply["decision"], reply["reason"]) == ("browser", "rule")


def test_the_right_click_menu_continues_it_too(
    server: LocalServer, side: BrowserSide, extensions: list[Extension], core: CoreRunner,
    expired: Job,
) -> None:  # fmt: skip
    firefox = connect(server, extensions)
    side.new_link(expired)
    link = {**AGAIN, "final_url": None, "filename": None, "size": None}
    assert firefox.ask("add", downloads=[link])["added"] == [expired.id]
    wait_for_state(core, expired.id, JobState.DONE)


def test_another_file_clicked_meanwhile_is_an_ordinary_download(
    server: LocalServer, side: BrowserSide, extensions: list[Extension], asker: FakeAsker,
    core: CoreRunner, expired: Job,
) -> None:  # fmt: skip
    firefox = connect(server, extensions)
    firefox.ask("set_rules", changes={"min_size": 0})  # the fake file is tiny
    side.new_link(expired)
    catch = firefox.send("catch", download={**AGAIN, "size": SIZE + 1})
    asker.answer(asker.wait_for_question(), Answer(moltrex=False))
    assert firefox.reply_to(catch)["reason"] == "user"
    assert core.call(CoreAPI.get, expired.id).result(WAIT).state is JobState.FAILED
    assert firefox.ask("catch", download=AGAIN)["job"] == expired.id  # still waiting for its own


def test_a_failed_download_nobody_asked_a_link_for_is_left_alone(
    server: LocalServer,
    extensions: list[Extension],
    asker: FakeAsker,
    core: CoreRunner,
    expired: Job,
) -> None:
    firefox = connect(server, extensions)
    firefox.ask("set_rules", changes={"min_size": 0})
    catch = firefox.send("catch", download=AGAIN)
    asker.answer(asker.wait_for_question(), Answer(moltrex=False))
    assert firefox.reply_to(catch)["reason"] == "user"
    assert core.call(CoreAPI.get, expired.id).result(WAIT).state is JobState.FAILED


def test_a_private_window_s_click_is_never_looked_at(
    server: LocalServer, side: BrowserSide, extensions: list[Extension], core: CoreRunner,
    expired: Job,
) -> None:  # fmt: skip
    firefox = connect(server, extensions)
    side.new_link(expired)
    reply = firefox.ask("catch", download={**AGAIN, "private": True})
    assert (reply["decision"], reply["reason"]) == ("browser", "rule")
    assert core.call(CoreAPI.get, expired.id).result(WAIT).state is JobState.FAILED


def test_the_page_opens_in_the_browser_the_download_came_from(
    server: LocalServer, side: BrowserSide, extensions: list[Extension], expired: Job
) -> None:
    firefox = opener(server, extensions)
    chrome = opener(server, extensions, "chromium")  # connected last
    side.new_link(expired)
    request = firefox.next_message()
    assert request is not None and request["type"] == "open_page"
    from_chrome = replace(expired, request=RequestInfo(page=expired.request.page, user_agent="X"))
    side.new_link(from_chrome)
    request = chrome.next_message()
    assert request is not None and request["type"] == "open_page"


def test_without_an_extension_to_open_it_the_caller_hears_at_once(
    server: LocalServer, side: BrowserSide, extensions: list[Extension], expired: Job
) -> None:
    assert side.new_link(expired).result(0) is False  # no browser is here
    old = connect(server, extensions)  # one that doesn't know open_page
    assert side.new_link(expired).result(0) is False
    assert old.next_message(0.1) is None
    private = replace(expired, request=replace(expired.request, private=True))
    opener(server, extensions)
    assert side.new_link(private).result(0) is False  # never its page in a normal window


@pytest.mark.parametrize("how", ["refuses", "fails", "leaves", "hangs"])
def test_an_extension_that_doesnt_open_it_says_so_in_the_end(
    server: LocalServer,
    side: BrowserSide,
    extensions: list[Extension],
    expired: Job,
    how: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("moltrex.browser.side.OPEN_TIMEOUT", 0.2 if how == "hangs" else 60.0)
    firefox = opener(server, extensions)
    opening = side.new_link(expired)
    request = firefox.next_message()
    assert request is not None
    if how == "refuses":
        send(firefox.sock, {"v": 1, "type": "page_opened", "re": request["id"], "ok": False})
    elif how == "fails":
        send(firefox.sock, {"v": 1, "type": "error", "re": request["id"], "code": "failed",
                            "message": "No window."})  # fmt: skip
    elif how == "leaves":
        firefox.close()
    assert opening.result(WAIT) is False


def _wait_for_task(backend: FakeDownloader) -> Any:
    deadline = threading.Event()
    for _ in range(int(WAIT / 0.01)):
        if backend.tasks:
            return backend.tasks[-1]
        deadline.wait(0.01)
    raise AssertionError("the download never started")


# --- failures ------------------------------------------------------------------------------------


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
