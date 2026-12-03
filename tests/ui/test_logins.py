# SPDX-License-Identifier: GPL-3.0-or-later
"""Sites that want a username and password: the queue, saved logins, refusals (D52)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace

import pytest
from pytestqt.qtbot import QtBot

from moltrex.core.events import JobChanged, JobRemoved, LoginNeeded
from moltrex.core.failures import ErrorKind
from moltrex.core.job import Job, JobError, JobState, SiteLogin
from moltrex.platform.keyring import KeyringError
from moltrex.ui.controller import AppController
from moltrex.ui.logins import REALM_MAX, Logins
from moltrex.ui.models import JobListModel
from tests.ui.qt import args
from tests.ui.test_controller import FakeCommands

SITE = "https://files.example.com"
OTHER = "https://nas.local:8080"


class FakeKeyring:
    def __init__(self, *, broken: bool = False) -> None:
        self.saved: dict[str, SiteLogin] = {}
        self.calls: list[str] = []
        self.threads: set[str] = set()
        self.broken = broken
        self._lock = threading.Lock()

    def _note(self, call: str) -> None:
        with self._lock:
            self.calls.append(call)
            self.threads.add(threading.current_thread().name)
        if self.broken:
            raise KeyringError("no keyring")

    def find(self, site: str) -> SiteLogin | None:
        self._note(f"find {site}")
        return self.saved.get(site)

    def save(self, login: SiteLogin) -> None:
        self._note(f"save {login.site}")
        self.saved[login.site] = login

    def forget(self, site: str) -> None:
        self._note(f"forget {site}")
        self.saved.pop(site, None)


def failed(job_id: str, url: str = f"{SITE}/f.iso") -> Job:
    job = Job.create(url, now=1.0)
    return replace(
        job, id=job_id, state=JobState.FAILED, error=JobError(ErrorKind.NEEDS_PASSWORD, "401")
    )


class World:
    def __init__(self, keyring: FakeKeyring | None) -> None:
        self.model = JobListModel()
        self.model.load([failed("a"), failed("b"), failed("c", f"{OTHER}/x")], seq=0)
        self.commands = FakeCommands()
        self.controller = AppController(self.model, self.commands)
        self.keyring = keyring
        self.logins = Logins(self.controller, self.model, keyring)

    def ask(
        self, job_id: str, site: str = SITE, *, rejected: bool = False, realm: str = ""
    ) -> None:
        self.logins.on_event(1, LoginNeeded(job_id, site, realm or None, rejected=rejected))

    @property
    def current(self) -> dict[str, object]:
        return dict(self.logins.property("current"))

    def logged_in(self) -> list[tuple[object, ...]]:
        return [a for name, a in self.commands.calls if name == "log_in"]

    def close(self) -> None:
        self.logins.close()
        self.controller.stop()


@pytest.fixture
def keyring() -> FakeKeyring:
    return FakeKeyring()


@pytest.fixture
def world(qtbot: QtBot, keyring: FakeKeyring) -> Iterator[World]:
    del qtbot
    made = World(keyring)
    yield made
    made.close()


def test_a_site_with_no_saved_login_asks(qtbot: QtBot, world: World) -> None:
    world.ask("a", realm="Members only")
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    assert world.current == {
        "jobId": "a",
        "host": "files.example.com",
        "realm": "Members only",
        "rejected": False,
        "savedFailed": False,
        "username": "",
        "canRemember": True,
    }
    assert world.keyring is not None
    assert world.keyring.calls == [f"find {SITE}"]
    assert world.keyring.threads == {"moltrex-keyring_0"}  # never the GUI thread


def test_a_saved_login_answers_without_asking(qtbot: QtBot, world: World) -> None:
    assert world.keyring is not None
    world.keyring.saved[SITE] = SiteLogin(SITE, "alice", "s3cret")
    world.ask("a")
    qtbot.waitUntil(lambda: world.logged_in() == [("a", "alice", "s3cret")])
    assert world.current == {}


def test_a_refused_saved_login_is_forgotten_and_asked_for(qtbot: QtBot, world: World) -> None:
    keyring = world.keyring
    assert keyring is not None
    keyring.saved[SITE] = SiteLogin(SITE, "alice", "old")
    world.ask("a")
    qtbot.waitUntil(lambda: len(world.logged_in()) == 1)
    world.ask("a", rejected=True)
    assert world.current["savedFailed"] is True
    assert world.current["username"] == "alice"  # filled in again; the password isn't
    qtbot.waitUntil(lambda: SITE not in keyring.saved)


def test_a_typed_login_refused_asks_again(qtbot: QtBot, world: World) -> None:
    world.ask("a")
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    world.logins.submit("alice", "typo", False)
    assert world.current == {}
    world.ask("a", rejected=True)
    assert world.current["rejected"] is True and world.current["savedFailed"] is False
    assert world.current["username"] == "alice"


def test_one_answer_serves_every_download_waiting_on_that_site(qtbot: QtBot, world: World) -> None:
    world.ask("a")
    world.ask("c", OTHER)
    world.ask("b")
    qtbot.waitUntil(lambda: len(world.keyring.calls) == 3 if world.keyring else False)
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    world.logins.submit("alice", "pw", False)
    assert sorted(world.logged_in()) == [("a", "alice", "pw"), ("b", "alice", "pw")]
    assert world.current["jobId"] == "c"  # the other site still waits its turn


def test_remember_saves_and_not_remembering_forgets(qtbot: QtBot, world: World) -> None:
    keyring = world.keyring
    assert keyring is not None
    world.ask("a")
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    world.logins.submit("alice", "pw", True)
    qtbot.waitUntil(lambda: keyring.saved.get(SITE) == SiteLogin(SITE, "alice", "pw"))
    world.ask("b", rejected=True)
    world.logins.submit("alice", "pw2", False)
    qtbot.waitUntil(lambda: SITE not in keyring.saved)


def test_a_keyring_that_fails_says_so_and_still_asks(qtbot: QtBot) -> None:
    world = World(FakeKeyring(broken=True))
    try:
        world.ask("a")
        qtbot.waitUntil(lambda: world.current.get("jobId") == "a")  # find failed: just ask
        with qtbot.waitSignal(world.controller.notice) as notice:
            world.logins.submit("alice", "pw", True)
        assert "couldn't save the login in your keyring" in args(notice)[0]
        assert world.logged_in() == [("a", "alice", "pw")]  # the download goes on anyway
    finally:
        world.close()


def test_without_a_keyring_there_is_nothing_to_remember(qtbot: QtBot) -> None:
    del qtbot
    world = World(None)
    try:
        world.ask("a")
        assert world.current["canRemember"] is False
        world.logins.submit("alice", "pw", True)  # harmless
        assert world.logged_in() == [("a", "alice", "pw")]
    finally:
        world.close()


def test_cancel_leaves_it_to_the_cards_sign_in(qtbot: QtBot, world: World) -> None:
    world.ask("a")
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    world.logins.dismiss()
    assert world.current == {}
    world.logins.signIn("a")  # the error card's "Sign in…"
    assert world.current["jobId"] == "a"
    assert world.keyring is not None and world.keyring.calls == [f"find {SITE}"]


def test_sign_in_after_a_restart_lets_the_site_ask_again(world: World) -> None:
    world.logins.signIn("b")  # no question remembered for it: Moltrex restarted
    assert world.commands.calls == [("resume", ("b",))]
    assert world.current == {}


def test_a_download_that_moved_on_or_went_drops_its_question(qtbot: QtBot, world: World) -> None:
    world.ask("a")
    world.ask("c", OTHER)
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    running = replace(failed("a"), state=JobState.RUNNING, error=None)
    world.model.apply(2, JobChanged(running))
    world.logins.on_event(2, JobChanged(running))
    assert world.current["jobId"] == "c"
    world.model.apply(3, JobRemoved("c"))
    world.logins.on_event(3, JobRemoved("c"))
    assert world.current == {}


def test_the_servers_realm_is_kept_short(qtbot: QtBot, world: World) -> None:
    world.ask("a", realm="x" * 500)
    qtbot.waitUntil(lambda: world.current.get("jobId") == "a")
    realm = str(world.current["realm"])
    assert len(realm) == REALM_MAX and realm.endswith("…")


def test_no_password_ever_reaches_qml(qtbot: QtBot, world: World) -> None:
    assert world.keyring is not None
    world.keyring.saved[SITE] = SiteLogin(SITE, "alice", "s3cret")
    world.ask("a")
    qtbot.waitUntil(lambda: len(world.logged_in()) == 1)
    world.ask("a", rejected=True)
    assert "s3cret" not in repr(world.current)
