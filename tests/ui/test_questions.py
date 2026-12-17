# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser's question, "Download with Moltrex?" (D57). It's asked from the browser side's
thread and shown in a small window of its own, even when the main window was never built. It's
answered by every route a person has, one question at a time, and never left unanswered when
Moltrex closes."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import replace

import pytest
from PySide6.QtCore import QObject, Qt
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from moltrex.app import open_core
from moltrex.browser.question import Answer, Question
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui.window import UiSession
from tests.fakes import FakeDownloader
from tests.ui.qt import click, item

WAIT_MS = 15_000

ISO = Question(
    key="s1:2",
    url="https://mirror.lumen-linux.example/44/Lumen-KDE-Live-x86_64-44.iso",
    filename="Lumen-KDE-Live-x86_64-44.iso",
    size=2_400_000_000,
    site="lumen-linux.example",
    browser="firefox",
)
GGUF = Question(
    key="s2:7",
    url="https://cdn.models.example/Qwen3-14B-Q4_K_M.gguf",
    filename="",
    size=None,
    site="models.example",
    browser="chromium",
)


class Answers:
    """Collects what each question was answered, thread-safely."""

    def __init__(self) -> None:
        self.got: dict[str, Answer] = {}
        self._lock = threading.Lock()

    def to(self, key: str) -> Callable[[Answer], None]:
        def answered(answer: Answer) -> None:
            with self._lock:
                self.got[key] = answer

        return answered


@pytest.fixture
def core(isolated_home: object) -> Iterator[CoreRunner]:
    del isolated_home
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"x")],
    )
    runner.start()
    yield runner
    runner.stop()


def make_session(qtbot: QtBot, core: CoreRunner, **options: object) -> UiSession:
    made = UiSession(core, **options)  # type: ignore[arg-type]
    assert made.ok, made.errors
    qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
    return made


@pytest.fixture
def session(qtbot: QtBot, core: CoreRunner) -> Iterator[UiSession]:
    made = make_session(qtbot, core)
    yield made
    made.close()
    assert made.errors == [], made.errors  # not one QML warning


@pytest.fixture
def answers() -> Answers:
    return Answers()


def ask_from_another_thread(session: UiSession, question: Question, answers: Answers) -> None:
    """As the browser side does: from its worker thread, not the Qt one."""
    asker = threading.Thread(
        target=session.questions.ask, args=(question, answers.to(question.key))
    )
    asker.start()
    asker.join()


def asked_window(qtbot: QtBot, session: UiSession) -> QQuickWindow:
    def built() -> bool:
        made = session.shell.property("questionWindow")
        return isinstance(made, QQuickWindow) and made.isVisible()

    qtbot.waitUntil(built, timeout=WAIT_MS)
    window = session.shell.property("questionWindow")
    assert isinstance(window, QQuickWindow)
    return window


def text(window: QQuickWindow, name: str) -> str:
    return str(item(window, name).property("text"))


# --- what it says ---------------------------------------------------------------------------


def test_it_asks_in_a_window_of_its_own_with_what_only_moltrex_knows(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    assert win is not session.window
    assert win.title() == "Moltrex"
    assert text(win, "questionIntro") == "Firefox started a download from lumen-linux.example."
    assert text(win, "questionName") == "Lumen-KDE-Live-x86_64-44.iso"
    assert text(win, "questionDetail") == "2.24 GB · Disk image"  # binary units, as everywhere
    qtbot.waitUntil(lambda: "free after." in text(win, "placeHint"), timeout=WAIT_MS)
    hint = text(win, "placeHint")
    assert hint.startswith("Goes to ~") and "Downloads" in hint and "Disk images. " in hint
    place = win.findChild(QObject, "savePlaceQuestion")
    assert place is not None and place.property("hintWarning") is False
    assert text(win, "rememberBox") == "Do the same for lumen-linux.example from now on"
    assert not item(win, "questionWaiting").isVisible()


@pytest.mark.parametrize("site", ["my_nas", "::1", ""])
def test_no_rule_is_offered_where_none_can_be_made(
    qtbot: QtBot, session: UiSession, answers: Answers, site: str
) -> None:
    ask_from_another_thread(session, replace(ISO, site=site), answers)
    win = asked_window(qtbot, session)
    assert not item(win, "rememberBox").isVisible()
    assert site in text(win, "questionIntro")


def test_an_unknown_size_and_name_still_read_well(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, GGUF, answers)
    win = asked_window(qtbot, session)
    assert text(win, "questionIntro") == "Your browser started a download from models.example."
    assert text(win, "questionName") == "Qwen3-14B-Q4_K_M.gguf"  # from the link
    assert text(win, "questionDetail") == "Size unknown · AI model"
    qtbot.waitUntil(lambda: text(win, "placeHint").endswith(" free."), timeout=WAIT_MS)


def test_a_file_bigger_than_the_room_left_says_so(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    from dataclasses import replace

    ask_from_another_thread(session, replace(ISO, size=10**18), answers)
    win = asked_window(qtbot, session)
    qtbot.waitUntil(lambda: text(win, "placeHint").startswith("Not enough room"), timeout=WAIT_MS)
    place = win.findChild(QObject, "savePlaceQuestion")
    assert place is not None and place.property("hintWarning") is True  # drawn to be noticed


# --- answering ------------------------------------------------------------------------------


def test_enter_downloads_with_moltrex_sorted_by_type(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    QTest.keyClick(win, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: ISO.key in answers.got, timeout=WAIT_MS)
    assert answers.got[ISO.key] == Answer(moltrex=True)
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=WAIT_MS)


def test_escape_lets_the_browser_have_it_without_a_rule_even_when_ticked(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    click(win, item(win, "rememberBox"))  # ticked, then backed out of (D64)
    assert item(win, "rememberBox").property("checked") is True
    QTest.keyClick(win, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: ISO.key in answers.got, timeout=WAIT_MS)
    assert answers.got[ISO.key] == Answer(moltrex=False, remember=False)


def test_closing_the_window_lets_the_browser_have_it_without_a_rule_even_when_ticked(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    click(win, item(win, "rememberBox"))  # ticked, then the close button (D64)
    assert item(win, "rememberBox").property("checked") is True
    win.close()
    qtbot.waitUntil(lambda: ISO.key in answers.got, timeout=WAIT_MS)
    assert answers.got[ISO.key] == Answer(moltrex=False, remember=False)


def test_the_buttons_answer_with_the_tick_box_and_the_folder_chosen(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    click(win, item(win, "rememberBox"))
    place = win.findChild(QObject, "savePlaceQuestion")
    assert place is not None
    place.setProperty("place", "videos")  # as the Select does
    click(win, item(win, "downloadButton"))
    qtbot.waitUntil(lambda: ISO.key in answers.got, timeout=WAIT_MS)
    assert answers.got[ISO.key] == Answer(moltrex=True, category="videos", remember=True)


def test_the_browser_button_carries_the_tick_box_too(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    click(win, item(win, "rememberBox"))
    click(win, item(win, "letBrowserButton"))
    qtbot.waitUntil(lambda: ISO.key in answers.got, timeout=WAIT_MS)
    assert answers.got[ISO.key] == Answer(moltrex=False, remember=True)


# --- several at once, withdrawn, and Moltrex closing ----------------------------------------------


def test_questions_wait_their_turn_without_undoing_the_choice_in_progress(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    click(win, item(win, "rememberBox"))
    ask_from_another_thread(session, GGUF, answers)
    qtbot.waitUntil(lambda: item(win, "questionWaiting").isVisible(), timeout=WAIT_MS)
    assert text(win, "questionWaiting") == "1 more waiting"
    assert item(win, "rememberBox").property("checked") is True  # still the user's choice
    click(win, item(win, "letBrowserButton"))
    qtbot.waitUntil(lambda: text(win, "questionName") == "Qwen3-14B-Q4_K_M.gguf", timeout=WAIT_MS)
    assert item(win, "rememberBox").property("checked") is False  # a new question starts fresh
    assert win.isVisible()
    assert answers.got == {ISO.key: Answer(moltrex=False, remember=True)}


def test_a_withdrawn_question_goes_without_an_answer(
    qtbot: QtBot, session: UiSession, answers: Answers
) -> None:
    ask_from_another_thread(session, ISO, answers)
    win = asked_window(qtbot, session)
    threading.Thread(target=session.questions.withdraw, args=(ISO.key,)).start()
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=WAIT_MS)
    assert answers.got == {}


def test_closing_moltrex_lets_the_browser_have_everything_still_waiting(
    qtbot: QtBot, core: CoreRunner, answers: Answers
) -> None:
    made = make_session(qtbot, core)
    try:
        ask_from_another_thread(made, ISO, answers)
        ask_from_another_thread(made, GGUF, answers)
        asked_window(qtbot, made)
    finally:
        made.close()
    assert answers.got == {ISO.key: Answer(moltrex=False), GGUF.key: Answer(moltrex=False)}
    made.questions.ask(ISO, answers.to("late"))  # a catch arriving while it closes
    qtbot.waitUntil(lambda: "late" in answers.got, timeout=WAIT_MS)
    assert answers.got["late"] == Answer(moltrex=False)


def test_moltrex_waiting_in_the_tray_asks_without_building_its_window(
    qtbot: QtBot, core: CoreRunner, answers: Answers
) -> None:
    made = make_session(qtbot, core, background=True, tray=True)
    try:
        assert made.window is None
        ask_from_another_thread(made, ISO, answers)
        asked_window(qtbot, made)
        assert made.window is None  # the question came alone (D55: no GPU for nothing)
    finally:
        made.close()
    assert made.errors == [], made.errors
