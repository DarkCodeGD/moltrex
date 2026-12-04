# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings → Browser's "Check browser connection" in the window (D68): it runs off the Qt
thread, then says in plain words where each browser stands."""

from __future__ import annotations

import threading

from pytestqt.qtbot import QtBot

from moltrex.browser.reach import Reach
from moltrex.platform.native_messaging import State
from moltrex.ui.browsers import BrowserCheck

WAIT_MS = 5000


def reach(key: str, name: str, state: State = State.READY, **flags: bool) -> Reach:
    family = "firefox" if key == "firefox" else "chromium"
    return Reach(
        key, name, family, state, flags.get("repaired", False), flags.get("connected", False)
    )


def finished(qtbot: QtBot, check: BrowserCheck) -> None:
    check.check()
    qtbot.waitUntil(
        lambda: check.property("checked") and not check.property("busy"), timeout=WAIT_MS
    )


def test_each_browser_reads_as_where_it_stands(qtbot: QtBot) -> None:
    result = [
        reach("firefox", "Firefox", connected=True),
        reach("brave", "Brave", repaired=True),
        reach("chrome", "Google Chrome"),
        reach("vivaldi", "Vivaldi", State.MISSING),
    ]
    check = BrowserCheck(lambda: result)
    finished(qtbot, check)
    lines = check.property("lines")
    assert [(line["name"], line["text"], line["tone"]) for line in lines] == [
        ("Firefox", "Connected now", "connected"),
        ("Brave", "Set up just now", "ready"),
        ("Google Chrome", "Ready", "ready"),
        ("Vivaldi", "Can't reach Moltrex: its settings folder can't be written", "problem"),
    ]
    assert "Connected now" in check.property("summary")  # says what the words mean


def test_it_checks_off_the_qt_thread_and_once_at_a_time(qtbot: QtBot) -> None:
    release = threading.Event()
    threads: list[str] = []

    def slow() -> list[Reach]:
        threads.append(threading.current_thread().name)
        release.wait(WAIT_MS / 1000)
        return []

    check = BrowserCheck(slow)
    check.check()
    assert check.property("busy") is True
    check.check()  # a second click while it runs starts nothing
    release.set()
    qtbot.waitUntil(lambda: check.property("checked"), timeout=WAIT_MS)
    assert threads == ["moltrex-browser-check"]  # never the Qt thread (golden rule 2)
    assert check.property("busy") is False


def test_no_browser_yet_no_helper_and_a_failed_check_each_say_what_to_do(qtbot: QtBot) -> None:
    none_yet = BrowserCheck(list)
    finished(qtbot, none_yet)
    assert none_yet.property("lines") == []
    assert "Open one once, then check again" in none_yet.property("summary")

    no_helper = BrowserCheck(lambda: None)
    finished(qtbot, no_helper)
    assert "Reinstalling Moltrex" in no_helper.property("summary")

    def broken() -> list[Reach]:
        raise OSError("disk on fire")

    failed = BrowserCheck(broken)
    finished(qtbot, failed)
    assert failed.property("summary") == "The check didn't finish. Moltrex's log says why."
    assert "disk on fire" not in failed.property("summary")  # the log has it, not the window


def test_without_a_checker_there_is_nothing_to_offer(qtbot: QtBot) -> None:
    check = BrowserCheck(None)
    assert check.property("available") is False
    check.check()
    assert check.property("busy") is False
    del qtbot
