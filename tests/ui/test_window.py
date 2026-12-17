# SPDX-License-Identifier: GPL-3.0-or-later
"""The window against the real core, drawn offscreen and clicked like a user (D40, D41).
Phase 2's smoke test lives here."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import (
    Q_ARG,
    QMetaObject,
    QMimeData,
    QObject,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QClipboard,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QGuiApplication,
)
from PySide6.QtQml import QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from moltrex.app import open_core
from moltrex.browser.reach import Reach
from moltrex.core.api import CoreAPI
from moltrex.core.events import LoginNeeded
from moltrex.core.failures import ErrorKind
from moltrex.core.job import Job, JobState, RequestInfo, SiteLogin
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.platform import autostart, paths
from moltrex.platform.native_messaging import State
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui.controller import LinkOpener
from moltrex.ui.geometry import WindowSize
from moltrex.ui.geometry import load as load_size
from moltrex.ui.geometry import save as save_size
from moltrex.ui.icon import app_icon, render, source_for
from moltrex.ui.models import Role
from moltrex.ui.questions import Questions
from moltrex.ui.window import UiSession, run_window
from tests.fakes import FakeDownloader, ThreadGate
from tests.ui.qt import args, click, find, item
from tests.ui.test_awake import Recorder

WAIT_MS = 15_000
Theme_SLOW_MS = 600  # longer than Theme.slow, the slowest slide


@pytest.fixture
def gate() -> ThreadGate:
    """Downloads stay running until a test opens it."""
    return ThreadGate()


@pytest.fixture
def core(isolated_home: object, gate: ThreadGate) -> Iterator[CoreRunner]:
    del isolated_home
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"moltrex" * 1000, gate=gate)],
    )
    runner.start()
    yield runner
    gate.set()  # let anything still running finish, so stopping is quick
    runner.stop()


#: What Settings → Browser's connection check finds in these tests (D68): never the real
#: browsers' folders.
BROWSERS = [
    Reach("firefox", "Firefox", "firefox", State.READY, repaired=False, connected=True),
    Reach("brave", "Brave", "chromium", State.READY, repaired=True, connected=False),
    Reach("vivaldi", "Vivaldi", "chromium", State.MISSING, repaired=False, connected=False),
]


@pytest.fixture
def session(qtbot: QtBot, core: CoreRunner) -> Iterator[UiSession]:
    made = UiSession(core, browser_check=lambda: BROWSERS)
    assert made.ok, made.errors
    qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
    yield made
    made.close()
    assert made.errors == [], made.errors  # not one QML warning, start to finish


def window(session: UiSession) -> QQuickWindow:
    made = session.window
    assert made is not None, "no window built (yet)"
    return made


def add(
    qtbot: QtBot,
    session: UiSession,
    core: CoreRunner,
    url: str,
    request: RequestInfo | None = None,
) -> Job:
    job = core.call(CoreAPI.add, url, request=request).result(timeout=10)
    qtbot.waitUntil(lambda: session.model.job(job.id) is not None, timeout=WAIT_MS)
    return job


def state(session: UiSession, job_id: str) -> JobState | None:
    job = session.model.job(job_id)
    return None if job is None else job.state


def role(session: UiSession, job_id: str, role: Role) -> object:
    model = session.model
    for row in range(model.rowCount()):
        if model.data(model.index(row, 0), Role.JOB_ID) == job_id:
            return model.data(model.index(row, 0), role)
    return None


def row_of(session: UiSession, job_id: str) -> QQuickItem:
    """The list's on-screen row for a download."""
    content = item(window(session), "jobList").property("contentItem")
    assert isinstance(content, QQuickItem)
    for child in content.childItems():
        if child.property("jobId") == job_id:
            return child
    raise AssertionError(f"no row for {job_id}")


def inspector_name(session: UiSession) -> str:
    found = find(window(session), "inspectorName")
    return "" if found is None else str(found.property("text"))


def press(qtbot: QtBot, session: UiSession, name: str) -> None:
    """Click the button called `name` the way a person would: once it has been drawn, not in
    the same instant it became visible (found afresh: the inspector is rebuilt when the
    selection changes). On a starved CPU a click sent within ~10 ms of the swap (Pause turning
    into Resume) can be dropped; no hand is that fast, and one frame later it always lands."""
    win = window(session)
    qtbot.waitUntil(lambda: (b := find(win, name)) is not None and b.isVisible())
    with qtbot.waitSignal(win.frameSwapped, timeout=WAIT_MS):
        win.update()
    click(win, item(win, name))


def test_the_window_mirrors_the_core_as_downloads_come_and_finish(
    qtbot: QtBot, core: CoreRunner, gate: ThreadGate
) -> None:
    first = core.call(CoreAPI.add, "fake://h/before.bin").result(timeout=10)
    session = UiSession(core)
    try:
        assert session.ok, session.errors
        qtbot.waitUntil(lambda: session.model.loaded, timeout=WAIT_MS)
        assert session.model.job(first.id) is not None  # from the first snapshot
        later = add(qtbot, session, core, "fake://h/after.bin")  # from an event
        gate.set()

        def both_done() -> bool:
            return all(state(session, j.id) is JobState.DONE for j in (first, later))

        qtbot.waitUntil(both_done, timeout=WAIT_MS)
        assert session.controller.property("doneCount") == 2
        assert session.errors == []
    finally:
        session.close()


def test_picking_a_row_opens_it_in_the_inspector(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    a = add(qtbot, session, core, "fake://h/alpha.iso")
    b = add(qtbot, session, core, "fake://h/beta.zip")
    assert inspector_name(session) == ""  # nothing picked yet: the empty state
    click(window(session), row_of(session, b.id))
    qtbot.waitUntil(lambda: inspector_name(session) == "beta.zip")
    click(window(session), row_of(session, a.id))
    qtbot.waitUntil(lambda: inspector_name(session) == "alpha.iso")


def test_pause_resume_and_a_two_step_cancel_from_the_inspector(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    job = add(qtbot, session, core, "fake://h/big.iso")
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.RUNNING, timeout=WAIT_MS)
    click(window(session), row_of(session, job.id))
    qtbot.waitUntil(lambda: inspector_name(session) == "big.iso")

    press(qtbot, session, "pauseButton")
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.PAUSED, timeout=WAIT_MS)
    press(qtbot, session, "resumeButton")
    qtbot.waitUntil(lambda: state(session, job.id) is not JobState.PAUSED, timeout=WAIT_MS)

    press(qtbot, session, "cancelButton")  # the first click only asks
    qtbot.wait(100)
    assert session.model.job(job.id) is not None
    assert item(window(session), "cancelButton").property("text") == "Click again to cancel"
    press(qtbot, session, "cancelButton")
    qtbot.waitUntil(lambda: session.model.job(job.id) is None, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: inspector_name(session) == "")  # the inspector lets go too...
    qtbot.waitUntil(lambda: item(window(session), "nothingSelected").isVisible())  # ...cleanly


def test_the_sidebar_and_search_filter_the_list(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    a = add(qtbot, session, core, "fake://h/fedora.iso")
    add(qtbot, session, core, "fake://h/report.pdf")
    core.call(CoreAPI.pause, a.id).result(timeout=10)
    qtbot.waitUntil(lambda: state(session, a.id) is JobState.PAUSED, timeout=WAIT_MS)

    click(window(session), item(window(session), "nav_paused"))
    assert session.jobs.property("group") == "paused"
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 1)
    click(window(session), item(window(session), "nav_all"))
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 2)

    item(window(session), "searchField").setProperty("text", "REPORT")
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 1)
    shown = session.jobs.data(session.jobs.index(0, 0), Role.NAME)
    assert shown == "report.pdf"
    item(window(session), "searchField").setProperty("text", "nothing like it")
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 0)
    qtbot.waitUntil(lambda: item(window(session), "emptyList").isVisible())
    assert "nothing like it" in str(item(window(session), "emptyList").property("title"))


def test_the_welcome_goes_for_good_once_hidden(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    """D53: the first-run card, until Hide; then the plain empty list, and never again."""
    win = window(session)
    card = item(win, "welcomeCard")
    qtbot.waitUntil(card.isVisible)
    assert "~/Downloads" in item(win, "welcomeWhere").property("text")
    press(qtbot, session, "welcomeHide")
    qtbot.waitUntil(lambda: saved(core).app.welcomed is True, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not card.isVisible() and item(win, "emptyList").isVisible())
    assert item(win, "emptyList").property("title") == "No downloads yet"
    again = UiSession(core)  # the next start
    try:
        qtbot.waitUntil(lambda: again.model.loaded, timeout=WAIT_MS)
        qtbot.waitUntil(lambda: in_ui(again, "app", "welcomed") is True, timeout=WAIT_MS)
        assert not item(window(again), "welcomeCard").isVisible()
    finally:
        again.close()


def test_the_first_download_ends_the_welcome(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    qtbot.waitUntil(lambda: in_ui(session, "app", "welcomed") is False, timeout=WAIT_MS)
    job = add(qtbot, session, core, "fake://h/first.iso")
    qtbot.waitUntil(lambda: saved(core).app.welcomed is True, timeout=WAIT_MS)
    core.call(CoreAPI.remove, job.id).result(timeout=10)  # empty again: no welcome back
    qtbot.waitUntil(lambda: session.model.rowCount() == 0, timeout=WAIT_MS)
    win = window(session)
    qtbot.waitUntil(lambda: item(win, "emptyList").isVisible())
    assert not item(win, "welcomeCard").isVisible()


def test_ctrl_v_on_the_window_opens_the_add_dialog_with_the_copied_link(
    qtbot: QtBot, session: UiSession
) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    clipboard.setText("https://example.com/big.iso")
    win = window(session)
    search = item(win, "searchField")
    search.forceActiveFocus()
    QTest.keyClick(win, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: search.property("text") == "https://example.com/big.iso")
    assert dialog(session).property("opened") is False  # the search box kept its paste
    search.setProperty("text", "")
    item(win, "jobList").forceActiveFocus()
    QTest.keyClick(win, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    qtbot.waitUntil(
        lambda: "https://example.com/big.iso" in item(win, "linksField").property("text")
    )


@pytest.mark.parametrize(
    ("group", "title"),
    [
        ("active", "Nothing downloading right now"),
        ("queued", "Nothing waiting"),
        ("paused", "Nothing paused"),
        ("done", "No finished downloads yet"),
        ("failed", "Nothing needs attention"),
    ],
)
def test_each_empty_view_says_what_it_is_for(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate, group: str, title: str
) -> None:
    job = add(qtbot, session, core, "fake://h/one.iso")
    core.call(CoreAPI.pause, job.id).result(timeout=10)
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.PAUSED, timeout=WAIT_MS)
    if group == "paused":
        core.call(CoreAPI.remove, job.id).result(timeout=10)
        add(qtbot, session, core, "fake://h/two.iso")  # running, so nothing is paused
    win = window(session)
    click(win, item(win, f"nav_{group}"))

    def empty_and_saying_so() -> None:
        # Says which part failed: the click (the view) or the filter (what's still in it). The
        # active case timed out once on Windows CI (2026-12-04) and never reproduced here.
        shown = session.jobs.property("group"), session.jobs.rowCount()
        assert shown == (group, 0), f"(view, rows) = {shown}"
        assert item(win, "emptyList").isVisible(), "the empty view is hidden"
        assert item(win, "emptyList").property("title") == title

    qtbot.waitUntil(empty_and_saying_so, timeout=WAIT_MS)


def test_the_sidebar_filters_by_category_and_search_finds_websites(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    assert not item(win, "nav_type_all").isVisible()  # no downloads, no categories
    clip = add(qtbot, session, core, "fake://videos.test/clip.mp4")
    add(qtbot, session, core, "fake://h/fedora.iso")
    add(qtbot, session, core, "fake://h/other.iso")
    qtbot.waitUntil(lambda: find(win, "nav_type_videos") is not None)
    assert item(win, "nav_type_disk_images").property("count") == 2
    press(qtbot, session, "nav_type_disk_images")
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 2)
    assert item(win, "nav_type_disk_images").property("current") is True

    item(win, "searchField").setProperty("text", "videos.test")  # the website, not the name
    press(qtbot, session, "nav_type_all")
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 1)
    assert session.jobs.data(session.jobs.index(0, 0), Role.NAME) == "clip.mp4"
    item(win, "searchField").setProperty("text", "")

    # the last video leaves while "Videos" is picked: back to all types, not an empty list
    press(qtbot, session, "nav_type_videos")
    qtbot.waitUntil(lambda: session.jobs.rowCount() == 1)
    core.call(CoreAPI.cancel, clip.id).result(timeout=10)
    qtbot.waitUntil(lambda: session.jobs.property("category") == "", timeout=WAIT_MS)
    qtbot.waitUntil(lambda: find(win, "nav_type_videos") is None)
    assert session.jobs.rowCount() == 2


def finish_two(qtbot: QtBot, session: UiSession, core: CoreRunner, gate: ThreadGate) -> list[Job]:
    jobs = [add(qtbot, session, core, f"fake://h/{n}") for n in ("one.zip", "two.zip")]
    gate.set()
    qtbot.waitUntil(
        lambda: all(state(session, j.id) is JobState.DONE for j in jobs), timeout=WAIT_MS
    )
    return [core.call(CoreAPI.get, j.id).result(timeout=10) for j in jobs]


def file_of(job: Job) -> Path:
    assert job.target_dir is not None and job.filename is not None
    return Path(job.target_dir) / job.filename


def clear_history(qtbot: QtBot, session: UiSession, *, trash: bool) -> None:
    win = window(session)
    assert not item(win, "historyBar").isVisible()  # only the Finished view is the history
    press(qtbot, session, "nav_done")
    press(qtbot, session, "clearHistoryOpen")
    confirm = win.findChild(QObject, "clearHistoryDialog")
    assert confirm is not None
    qtbot.waitUntil(lambda: confirm.property("opened") is True)
    assert confirm.property("height") > 100
    assert "The 2 finished downloads leave the list." in item(win, "clearHistoryText").property(
        "text"
    )
    if trash:
        press(qtbot, session, "trashFilesBox")
        qtbot.waitUntil(lambda: "Trash" in item(win, "clearHistoryText").property("text"))
    with qtbot.waitSignal(session.controller.notice, timeout=WAIT_MS) as notice:
        press(qtbot, session, "clearHistoryButton")
    assert args(notice)[0].startswith("Cleared 2 finished downloads from the history")
    assert session.model.rowCount() == 0
    qtbot.waitUntil(lambda: not item(win, "historyBar").isVisible())


def test_clear_history_keeps_the_files(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    jobs = finish_two(qtbot, session, core, gate)
    clear_history(qtbot, session, trash=False)
    assert all(file_of(j).exists() for j in jobs)


@pytest.mark.linux
def test_clear_history_can_send_the_files_to_the_trash(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    jobs = finish_two(qtbot, session, core, gate)
    clear_history(qtbot, session, trash=True)
    trash = Path(os.environ["XDG_DATA_HOME"]) / "Trash" / "files"
    assert not any(file_of(j).exists() for j in jobs)
    assert sorted(f.name for f in trash.iterdir()) == ["one.zip", "two.zip"]


@pytest.mark.linux
def test_one_file_goes_to_the_trash_from_the_inspector_after_asking_twice(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    one, two = finish_two(qtbot, session, core, gate)
    click(window(session), row_of(session, one.id))
    qtbot.waitUntil(lambda: inspector_name(session) == "one.zip")
    press(qtbot, session, "trashButton")
    qtbot.waitUntil(
        lambda: "Click again" in str(item(window(session), "trashButton").property("text"))
    )
    assert file_of(one).exists()  # one click only arms it
    press(qtbot, session, "trashButton")
    qtbot.waitUntil(lambda: session.model.job(one.id) is None, timeout=WAIT_MS)
    assert not file_of(one).exists() and file_of(two).exists()
    qtbot.waitUntil(lambda: item(window(session), "nothingSelected").isVisible())


def open_add_dialog(qtbot: QtBot, session: UiSession) -> QQuickWindow:
    press(qtbot, session, "addLinkButton")
    win = window(session)
    qtbot.waitUntil(lambda: (f := find(win, "linksField")) is not None and f.isVisible())
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    return win


def dialog(session: UiSession) -> QObject:
    found = window(session).findChild(QObject, "addDialog")
    assert found is not None
    return found


def test_links_are_added_from_the_add_dialog(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    assert item(window(session), "welcomeCard").isVisible()  # a first run: say what to do
    win = open_add_dialog(qtbot, session)
    item(win, "linksField").setProperty("text", "fake://h/one.bin\nthanks!\nfake://h/two.bin\n")
    qtbot.waitUntil(lambda: not item(win, "nameField").isVisible())  # a name is for one link
    assert item(win, "scanText").property("text") == (
        "2 links ready · 1 line without a link is skipped"
    )
    assert item(win, "addButton").property("text") == "Add 2 downloads"
    # Templates leave popups unsized: both must have set their own height
    assert dialog(session).property("height") > 300
    press(qtbot, session, "saveToSelect")
    choices = win.findChild(QObject, "saveToSelectPopup")
    assert choices is not None
    qtbot.waitUntil(lambda: choices.property("opened") is True)
    assert choices.property("height") > 200
    QTest.keyClick(win, Qt.Key.Key_Escape)  # closes the list, not the dialog
    qtbot.waitUntil(lambda: choices.property("visible") is False)
    assert dialog(session).property("opened") is True
    press(qtbot, session, "addButton")
    qtbot.waitUntil(lambda: session.model.rowCount() == 2, timeout=WAIT_MS)
    jobs = core.call(CoreAPI.list_jobs).result(timeout=10)
    assert all(j.target_dir is None or j.organise for j in jobs)  # sorted by type, as usual


def test_one_link_with_a_name_a_category_and_paused(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = open_add_dialog(qtbot, session)
    item(win, "linksField").setProperty("text", "fake://h/one.bin")
    qtbot.waitUntil(lambda: item(win, "nameField").isVisible())
    item(win, "nameField").setProperty("text", "renamed.bin")
    select = item(win, "saveToSelect")
    select.forceActiveFocus()
    QTest.keyClick(win, Qt.Key.Key_Down)  # from "sorted by type" to the first category
    qtbot.waitUntil(lambda: select.property("currentText") == "Videos")
    assert item(win, "placeHint").property("text").endswith("Videos.")
    press(qtbot, session, "pausedBox")
    press(qtbot, session, "addButton")
    qtbot.waitUntil(lambda: session.model.rowCount() == 1, timeout=WAIT_MS)
    (job,) = core.call(CoreAPI.list_jobs).result(timeout=10)
    assert job.filename == "renamed.bin" and job.state is JobState.PAUSED
    assert job.target_dir is not None and Path(job.target_dir).name == "Videos"


def test_links_can_go_to_a_folder_the_user_picks(
    qtbot: QtBot, core: CoreRunner, session: UiSession, tmp_path: Path
) -> None:
    win = open_add_dialog(qtbot, session)
    picked = tmp_path / "Picked"
    QMetaObject.invokeMethod(
        dialog(session), "useFolder", Q_ARG("QVariant", QUrl.fromLocalFile(str(picked)).toString())
    )
    select = item(win, "saveToSelect")  # the picked folder joins the list, chosen
    qtbot.waitUntil(lambda: str(select.property("currentText")).endswith("Picked"))
    assert str(item(win, "placeHint").property("text")).endswith("Picked.")
    item(win, "linksField").setProperty("text", "fake://h/a.bin fake://h/b.bin")
    press(qtbot, session, "addButton")
    qtbot.waitUntil(lambda: session.model.rowCount() == 2, timeout=WAIT_MS)
    jobs = core.call(CoreAPI.list_jobs).result(timeout=10)
    assert {j.target_dir for j in jobs} == {str(picked)}


def drag(win: QQuickWindow, urls: list[str], text: str, *, drop: bool | None = True) -> None:
    """A drag from another app (a browser) entering the window, moving, then dropping (True),
    leaving (False) or staying (None), through Qt's own event delivery, as a real drag
    arrives from the desktop."""
    data = QMimeData()
    if urls:
        data.setUrls([QUrl(u) for u in urls])
    if text:
        data.setText(text)
    at = QPointF(win.width() / 2, win.height() / 2)  # QPointF: the QPoint forms are deprecated
    copy, left = Qt.DropAction.CopyAction, Qt.MouseButton.LeftButton
    none = Qt.KeyboardModifier.NoModifier
    QGuiApplication.sendEvent(win, QDragEnterEvent(at, copy, data, left, none))
    QGuiApplication.sendEvent(win, QDragMoveEvent(at, copy, data, left, none))
    if drop:
        QGuiApplication.sendEvent(win, QDropEvent(at, copy, data, left, none))
    elif drop is False:
        QGuiApplication.sendEvent(win, QDragLeaveEvent())


@pytest.fixture
def clipboard() -> Iterator[QClipboard]:
    board = QGuiApplication.clipboard()
    assert board is not None
    yield board
    board.clear()  # the next test starts with nothing copied


def test_a_link_on_the_clipboard_is_waiting_in_the_add_dialog(
    qtbot: QtBot, core: CoreRunner, session: UiSession, clipboard: QClipboard
) -> None:
    win = window(session)
    clipboard.setText("look: https://a.test/copied.iso (the new one)\nhttps://a.test/2.zip")
    press(qtbot, session, "addLinkButton")
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    links = item(win, "linksField")
    assert links.property("text") == "https://a.test/copied.iso\nhttps://a.test/2.zip"
    assert links.property("selectedText") == links.property("text")  # typing replaces it
    assert item(win, "scanText").property("text") == "2 links ready · from the clipboard"
    links.setProperty("text", "https://a.test/other.iso")  # the user's own: no longer "from"
    qtbot.waitUntil(lambda: item(win, "scanText").property("text") == "1 link ready")
    QMetaObject.invokeMethod(dialog(session), "close")
    qtbot.waitUntil(lambda: dialog(session).property("visible") is False)
    clipboard.setText("just some words I copied")  # no link: the box starts empty
    press(qtbot, session, "addLinkButton")
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    assert links.property("text") == ""
    assert item(win, "scanText").property("text") == "Links start with https:// or magnet:"
    del core


def test_a_drop_wins_over_the_clipboard(
    qtbot: QtBot, session: UiSession, clipboard: QClipboard
) -> None:
    win = window(session)
    clipboard.setText("https://a.test/copied.iso")
    drag(win, ["fake://h/dropped.bin"], "fake://h/dropped.bin")
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    assert item(win, "linksField").property("text") == "fake://h/dropped.bin"
    assert "clipboard" not in item(win, "scanText").property("text")
    QMetaObject.invokeMethod(dialog(session), "close")
    qtbot.waitUntil(lambda: dialog(session).property("visible") is False)
    clipboard.setText("https://a.test/same.iso")  # copied, then dragged the same link
    drag(win, ["https://a.test/same.iso"], "https://a.test/same.iso")
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    assert item(win, "scanText").property("text") == "1 link ready"  # it came from the drop


def test_dropped_links_open_the_add_dialog_and_enter_adds_them(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    hint = item(win, "dropHint")
    drag(win, ["fake://h/dropped.bin"], "fake://h/dropped.bin", drop=False)
    qtbot.waitUntil(lambda: not hint.isVisible())  # a drag that leaves changes nothing
    assert dialog(session).property("opened") is False
    drag(win, ["fake://h/dropped.bin"], "", drop=None)  # held over the window
    qtbot.waitUntil(lambda: hint.isVisible() and hint.property("opacity") == 1)  # it says so
    drag(win, ["fake://h/dropped.bin"], "fake://h/dropped.bin")
    qtbot.waitUntil(lambda: dialog(session).property("opened") is True)
    qtbot.waitUntil(lambda: not hint.isVisible())
    assert item(win, "linksField").property("text") == "fake://h/dropped.bin"
    # a second drop while the dialog is open joins the first
    drag(win, [], "and this one: fake://h/second.bin")
    qtbot.waitUntil(
        lambda: (
            item(win, "linksField").property("text") == "fake://h/dropped.bin\nfake://h/second.bin"
        )
    )
    with qtbot.waitSignal(win.frameSwapped, timeout=WAIT_MS):
        win.update()
    QTest.keyClick(win, Qt.Key.Key_Return)  # the Add button has the focus after a drop
    qtbot.waitUntil(lambda: session.model.rowCount() == 2, timeout=WAIT_MS)
    del core


def test_a_dropped_file_explains_itself(qtbot: QtBot, session: UiSession, tmp_path: Path) -> None:
    win = window(session)
    drag(win, [QUrl.fromLocalFile(str(tmp_path / "x.iso")).toString()], "")
    toasts = item(win, "toasts")
    qtbot.waitUntil(lambda: toasts.property("count") == 1)
    assert dialog(session).property("opened") is False


def scene_rect(it: QQuickItem, width: float | None = None) -> QRectF:
    return it.mapRectToScene(QRectF(0, 0, it.width() if width is None else width, it.height()))


def find_all(root: QQuickItem, name: str) -> list[QQuickItem]:
    found, stack = [], [root]
    while stack:
        it = stack.pop()
        if it.objectName() == name:
            found.append(it)
        stack.extend(it.childItems())
    return found


def is_text(it: QQuickItem) -> bool:
    """A QML Text. One with an animation on it gets a class of its own, `QQuickText_QML_61`."""
    name = it.metaObject().className()
    return name == "QQuickText" or name.startswith("QQuickText_QML_")


def texts(root: QQuickItem, text: str) -> list[QQuickItem]:
    """The text items under `root` that say exactly this."""
    found, stack = [], [root]
    while stack:
        it = stack.pop()
        stack.extend(it.childItems())
        if is_text(it) and it.property("text") == text:
            found.append(it)
    return found


def assert_words_inside(box: QQuickItem, root: QQuickItem, *, scrolls: bool = False) -> None:
    """Every line of text shown under `root` lies wholly inside `box` (nothing cut off by a
    panel's edge, nothing running out of its card), measured by what the text really paints.
    In a box that `scrolls`, only the sides count: rows below the fold are meant to be."""
    edge = scene_rect(box).adjusted(-0.5, -0.5, 0.5, 0.5)
    if scrolls:
        edge.setTop(-1e9)
        edge.setBottom(1e9)
    stack, seen = [root], 0
    while stack:
        it = stack.pop()
        if not it.isVisible():
            continue
        stack.extend(it.childItems())
        if is_text(it) and it.property("text"):
            seen += 1
            painted = max(it.width(), float(it.property("contentWidth")))
            assert edge.contains(scene_rect(it, painted)), it.property("text")
    assert seen > 0


def test_the_words_stay_inside_their_boxes(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    panel = item(win, "inspectorPanel")
    assert_words_inside(panel, item(win, "nothingSelected"))
    list_box = item(win, "jobList").parentItem()
    assert list_box is not None
    for size in ((520, 600), (760, 700), (1360, 820)):  # the first-run welcome, any width
        win.resize(*size)
        qtbot.waitUntil(lambda: item(win, "welcomeCard").isVisible())
        assert_words_inside(list_box, item(win, "welcomeCard"))
    add(qtbot, session, core, "fake://h/alpha.iso")
    search = item(win, "searchField")
    search.setProperty("text", "a search far too long to fit on a single line of this list")
    qtbot.waitUntil(lambda: item(win, "emptyList").isVisible())
    assert_words_inside(list_box, item(win, "emptyList"))
    search.setProperty("text", "")
    for size in ((1360, 820), (520, 600)):
        win.resize(*size)
        drag(win, ["fake://h/dropped.bin"], "", drop=None)
        card = item(win, "dropCard")
        qtbot.waitUntil(lambda: item(win, "dropHint").property("opacity") == 1)
        assert_words_inside(card, card)
        assert scene_rect(win.contentItem()).contains(scene_rect(card))
        drag(win, ["fake://h/dropped.bin"], "", drop=False)
        qtbot.waitUntil(lambda: not item(win, "dropHint").isVisible())


def test_toasts_rise_inside_the_list_and_never_over_the_details(
    qtbot: QtBot, session: UiSession
) -> None:
    win = window(session)
    list_box = item(win, "jobList").parentItem()
    assert list_box is not None
    stack = item(win, "toasts")  # as tall as the toasts in it
    session.controller.notice.emit("That download has already finished.")
    qtbot.waitUntil(lambda: stack.property("count") == 1 and stack.height() > 0)
    for size in ((1360, 820), (1000, 760), (760, 700)):
        win.resize(*size)
        qtbot.waitUntil(lambda: scene_rect(list_box).contains(scene_rect(stack)))
        assert not scene_rect(stack).intersects(scene_rect(item(win, "inspectorPanel")))


def test_clearing_one_finished_download_speaks_of_its_file(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    win = window(session)
    job = add(qtbot, session, core, "fake://h/one.zip")
    gate.set()
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.DONE, timeout=WAIT_MS)
    press(qtbot, session, "nav_done")
    press(qtbot, session, "clearHistoryOpen")
    text = item(win, "clearHistoryText")
    qtbot.waitUntil(lambda: text.isVisible())
    assert text.property("text") == (
        "The finished download leaves the list. Its file stays where it is."
    )
    assert item(win, "trashFilesBox").property("text") == "Also move its file to the Trash"
    press(qtbot, session, "trashFilesBox")
    qtbot.waitUntil(lambda: "Its file goes to the Trash" in text.property("text"))


def test_a_refusal_and_a_finished_download_show_toasts(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    toasts = item(window(session), "toasts")
    session.controller.notice.emit("That download has already finished.")
    qtbot.waitUntil(lambda: toasts.property("count") == 1)
    job = add(qtbot, session, core, "fake://h/song.mp3")
    gate.set()
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.DONE, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: toasts.property("count") == 2)


def test_the_theme_button_switches_between_dark_and_light(qtbot: QtBot, session: UiSession) -> None:
    was_dark = session.theme.property("dark")
    click(window(session), item(window(session), "themeButton"))
    qtbot.waitUntil(lambda: session.theme.property("dark") is not was_dark)
    click(window(session), item(window(session), "themeButton"))
    qtbot.waitUntil(lambda: session.theme.property("dark") is was_dark)


def test_the_graph_folds_away_and_comes_back(qtbot: QtBot, session: UiSession) -> None:
    graph = item(window(session), "speedGraph")
    tall = graph.height()
    press(qtbot, session, "hideGraph")
    qtbot.waitUntil(lambda: graph.height() < tall / 2)
    press(qtbot, session, "showGraph")
    qtbot.waitUntil(lambda: graph.height() == pytest.approx(tall))


def test_a_running_download_keeps_the_computer_awake(qtbot: QtBot, core: CoreRunner) -> None:
    """Wired end to end (D50): the real controller's count and settings drive the inhibitor,
    and closing the window lets go."""
    inhibitor = Recorder()
    made = UiSession(core, inhibitor=inhibitor)
    try:
        qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
        assert inhibitor.calls == []
        add(qtbot, made, core, "fake://h/big.bin")  # the gate keeps it running
        qtbot.waitUntil(lambda: inhibitor.calls == ["hold"], timeout=WAIT_MS)
    finally:
        made.close()
    assert inhibitor.calls == ["hold", "release"]
    assert made.errors == []


def test_a_narrow_window_draws_no_hidden_close_button(qtbot: QtBot, session: UiSession) -> None:
    """Resized to narrow with nothing picked, the hidden details panel's ✕ was still drawn
    over the status bar: its icon is a Shape, and the last frame of the panel's slide stayed
    on screen (2026-12-03). With the status text blanked, that spot must be plain background."""
    win = window(session)
    win.resize(760, 720)
    close = item(win, "closeInspector")
    item(win, "statusSpace").setProperty("text", "")
    qtbot.wait(Theme_SLOW_MS)  # the panel's slide has finished
    with qtbot.waitSignal(win.frameSwapped, timeout=WAIT_MS):
        win.update()
    image = win.grabWindow()
    ratio = image.width() / win.width()
    corner = close.mapToScene(QPointF(0, 0))
    spot = {
        image.pixel(int((corner.x() + x) * ratio), int((corner.y() + y) * ratio))
        for x in range(int(close.width()))
        for y in range(int(close.height()))
        if (corner.y() + y) < win.height()
    }
    assert len(spot) == 1, f"{len(spot)} colours where only the status bar should be"


# --- the error card's buttons (D31) ----------------------------------------------------------


@contextlib.contextmanager
def failing(
    qtbot: QtBot,
    kind: ErrorKind,
    *,
    request: RequestInfo | None = None,
    link_opener: LinkOpener | None = None,
) -> Iterator[tuple[UiSession, CoreRunner, Job]]:
    """A session whose one download (asked for as `request` says) failed with `kind` (it works
    when tried again), shown in the inspector."""
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"moltrex" * 100, fail_at=0, retryable=False, fail_kind=kind)],
    )
    runner.start()
    made = UiSession(runner, link_opener=link_opener)
    try:
        qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
        job = add(qtbot, made, runner, "fake://h/broken.bin", request)
        qtbot.waitUntil(lambda: state(made, job.id) is JobState.FAILED, timeout=WAIT_MS)
        click(window(made), row_of(made, job.id))
        qtbot.waitUntil(lambda: inspector_name(made) == "broken.bin")
        yield made, runner, job
        assert made.errors == []
    finally:
        made.close()
        runner.stop()


PAGE = "https://lumen-linux.example/download"
BROWSER_JOB = RequestInfo(page=PAGE, user_agent="Firefox/161.0")


@pytest.mark.parametrize("by_extension", [True, False])
def test_an_expired_link_goes_back_to_its_page_and_says_how_it_goes_on(
    qtbot: QtBot, isolated_home: object, by_extension: bool
) -> None:
    """D73: the button opens the page the download came from, through the extension when it's
    there and the desktop's browser when it isn't, and the card says what to do next. Trying
    again (the site may have come back) forgets all that."""
    del isolated_home
    asked: list[str] = []
    pages: list[str] = []

    def link_opener(job: Job) -> Future[bool]:
        asked.append(job.id)
        future: Future[bool] = Future()
        future.set_result(by_extension)
        return future

    with failing(qtbot, ErrorKind.LINK_EXPIRED, request=BROWSER_JOB, link_opener=link_opener) as (
        session,
        _core,
        job,
    ):
        session.controller.open_page = pages.append
        win = window(session)
        assert item(win, "fixButton").property("text") == "Get a new link"
        press(qtbot, session, "fixButton")
        qtbot.waitUntil(lambda: role(session, job.id, Role.STATUS_TEXT) == "Waiting for link")
        assert asked == [job.id]
        assert pages == ([] if by_extension else [PAGE])
        action = str(role(session, job.id, Role.ERROR_ACTION))
        assert ("Its page is open in your browser" in action) is by_extension
        assert ("If Moltrex's extension is there" in action) is not by_extension
        press(qtbot, session, "retryTooButton")
        qtbot.waitUntil(lambda: state(session, job.id) is JobState.DONE, timeout=WAIT_MS)
        assert role(session, job.id, Role.STATUS_TEXT) == "Finished"


def test_a_status_never_runs_out_of_its_column(qtbot: QtBot, isolated_home: object) -> None:
    """At every width, whole; and a translation too long for the column ends in "…"."""
    del isolated_home
    with failing(qtbot, ErrorKind.LINK_EXPIRED, request=BROWSER_JOB) as (session, _core, job):
        session.controller.open_page = lambda _url: None
        session.controller.getNewLink(job.id)
        qtbot.waitUntil(lambda: role(session, job.id, Role.STATUS_TEXT) == "Waiting for link")
        win = window(session)
        for size in ((1360, 820), (1000, 760), (760, 700)):
            win.resize(*size)
            row = row_of(session, job.id)
            qtbot.waitUntil(lambda row=row: row.width() > 0)
            [words] = texts(row, "Waiting for link")
            if sys.platform != "win32":  # its test machine has a wider stand-in font
                assert words.property("truncated") is False
            assert_words_inside(row, words)
        label = words.parentItem()
        assert label is not None
        label.setProperty("text", "Warten auf einen neuen Link von der Website")
        qtbot.waitUntil(lambda: words.property("truncated") is True)
        assert_words_inside(row, words)


def test_a_private_window_s_page_is_never_opened(qtbot: QtBot, isolated_home: object) -> None:
    del isolated_home
    pages: list[str] = []
    private = replace(BROWSER_JOB, private=True)
    with failing(qtbot, ErrorKind.NEEDS_SIGN_IN, request=private) as (session, _core, job):
        session.controller.open_page = pages.append
        press(qtbot, session, "fixButton")
        qtbot.waitUntil(lambda: role(session, job.id, Role.STATUS_TEXT) == "Waiting for link")
        assert "private window" in str(role(session, job.id, Role.ERROR_ACTION))
        assert pages == []


def test_a_pasted_link_opens_itself(qtbot: QtBot, isolated_home: object) -> None:
    """Nobody knows which page it was on, so the button says only what it does."""
    del isolated_home
    with failing(qtbot, ErrorKind.LINK_EXPIRED) as (session, _core, _job):
        assert item(window(session), "fixButton").property("text") == "Open in browser"


def test_a_full_drive_can_simply_be_tried_again(qtbot: QtBot, isolated_home: object) -> None:
    """The fix is "Change folder…", but freeing up space is the other way out: "Try again"
    sits beside it for when that's done."""
    del isolated_home
    with failing(qtbot, ErrorKind.DISK_FULL) as (session, _core, job):
        assert item(window(session), "fixButton").property("text") == "Change folder…"
        press(qtbot, session, "retryTooButton")
        qtbot.waitUntil(lambda: state(session, job.id) is JobState.DONE, timeout=WAIT_MS)


def test_a_proxy_problem_opens_the_proxy_settings(qtbot: QtBot, isolated_home: object) -> None:
    del isolated_home
    with failing(qtbot, ErrorKind.PROXY) as (session, _core, _job):
        win = window(session)
        assert item(win, "fixButton").property("text") == "Proxy settings…"
        press(qtbot, session, "fixButton")
        page = item(win, "settingsPage")
        qtbot.waitUntil(lambda: page.isVisible() and page.property("section") == "network")


def test_an_internal_error_copies_a_bug_report(qtbot: QtBot, isolated_home: object) -> None:
    del isolated_home
    with failing(qtbot, ErrorKind.INTERNAL) as (session, _core, _job):
        with qtbot.waitSignal(session.controller.notice, timeout=WAIT_MS) as notice:
            press(qtbot, session, "fixButton")
        assert "bug report is on the clipboard" in args(notice)[0]
        clipboard = QGuiApplication.clipboard()
        assert clipboard is not None
        text = clipboard.text()
        assert text.startswith("Moltrex ") and "Problem: internal" in text
        assert "broken.bin" not in text  # never the file or the link (rule 4)


def test_a_site_that_wants_a_login_gets_one_from_the_dialog(
    qtbot: QtBot, isolated_home: object
) -> None:
    """D52 end to end: the site asks, the dialog opens by itself, a wrong password is said so,
    the right one finishes the download. (No keyring in tests: nothing to remember.)"""
    del isolated_home
    site = "fake://h"
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"moltrex" * 100, needs_login=SiteLogin(site, "alice", "pw"))],
    )
    runner.start()
    made = UiSession(runner)
    try:
        qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
        win = window(made)
        dialog = win.findChild(QObject, "signInDialog")
        assert dialog is not None
        job = add(qtbot, made, runner, "fake://h/members.bin")
        qtbot.waitUntil(lambda: dialog.property("opened") is True, timeout=WAIT_MS)
        assert item(win, "signInTitle").property("text") == "Sign in to h"
        assert not item(win, "signInRemember").isVisible()  # no keyring to keep it in

        item(win, "signInUser").setProperty("text", "alice")
        item(win, "signInPassword").setProperty("text", "wrong")
        click(win, item(win, "signInButton"))
        qtbot.waitUntil(lambda: item(win, "signInProblem").isVisible(), timeout=WAIT_MS)
        qtbot.waitUntil(lambda: dialog.property("opened") is True)  # back, saying why
        assert item(win, "signInUser").property("text") == "alice"  # kept
        assert item(win, "signInPassword").property("text") == ""  # never kept

        item(win, "signInPassword").setProperty("text", "pw")
        click(win, item(win, "signInButton"))
        qtbot.waitUntil(lambda: state(made, job.id) is JobState.DONE, timeout=WAIT_MS)
        qtbot.waitUntil(lambda: dialog.property("opened") is False)
        assert made.errors == []
    finally:
        made.close()
        runner.stop()


def test_the_servers_words_are_shown_as_text_never_as_markup(
    qtbot: QtBot, session: UiSession
) -> None:
    """The realm is whatever the server sent: it must not become a link or a picture."""
    win = window(session)
    session.model.load([], seq=0)
    session.logins.on_event(1, LoginNeeded("j", "https://evil.test", "<b>Bank</b>", False))
    qtbot.waitUntil(lambda: item(win, "signInText").isVisible())
    text = item(win, "signInText")
    assert "<b>Bank</b>" in text.property("text")
    plain = QQmlExpression(
        session.engine.contextForObject(text), text, "textFormat === Text.PlainText"
    ).evaluate()[0]
    assert plain is True


# --- Settings (D46) ---------------------------------------------------------------------------


def saved(core: CoreRunner) -> Settings:
    return core.call(CoreAPI.get_settings).result(timeout=10)


def open_settings(qtbot: QtBot, session: UiSession, section: str = "downloads") -> QQuickItem:
    win = window(session)
    page = item(win, "settingsPage")
    if not win.property("settingsOpen"):
        press(qtbot, session, "settingsButton")
    qtbot.waitUntil(lambda: page.isVisible() and page.property("opacity") == 1)
    page.setProperty("section", section)
    qtbot.waitUntil(lambda: item(win, "settingsTitle").property("text") != "")
    return page


def in_ui(session: UiSession, section: str, key: str) -> object:
    """The saved value as the window knows it. It arrives through the event bridge a moment
    after the core saves, so wait for this before acting on what the window shows."""
    return session.controller.property("settingsValues")[section][key]


def scroll_to(qtbot: QtBot, session: UiSession, name: str) -> None:
    """Scroll Settings until `name` is in view, as a person would before clicking it."""
    win = window(session)
    content = item(win, "settingsContent")

    def frame() -> None:
        # A Column places new rows in the next frame's polish: until then they all sit at y 0.
        with qtbot.waitSignal(win.frameSwapped, timeout=WAIT_MS):
            win.update()

    def bottom() -> float:  # where a click would land: the same mapping as `click`
        target = item(win, name)
        return target.mapToScene(QPointF(0, target.height())).y()

    frame()
    furthest = content.property("contentHeight") - content.height()
    top = item(win, name).mapToItem(content.property("contentItem"), QPointF(0, 0)).y()
    content.setProperty("contentY", max(0.0, min(top - 40, furthest)))  # past the end snaps back
    frame()
    assert bottom() <= win.height(), f"{name} can't be scrolled into view"


def commit(field: QQuickItem, text: str) -> None:
    """Type into a settings field and leave it (Enter or Tab), as a user does."""
    field.setProperty("text", text)
    assert QMetaObject.invokeMethod(field, "editingFinished")


def test_network_shows_what_the_desktops_proxy_is(
    qtbot: QtBot, session: UiSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default, "Same as the desktop", used to connect directly whatever the desktop
    said. Now it follows it (D49), and the page says what that is, read as it opens."""
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    monkeypatch.setenv("https_proxy", "http://bob:hunter2@proxy.lan:3128")
    page = open_settings(qtbot, session, "network")

    def shown() -> str:  # the rows are rebuilt when the sentence changes: find it afresh
        return str(item(window(session), "row_proxy_mode").property("help"))

    qtbot.waitUntil(lambda: "proxy.lan:3128" in shown())
    assert "hunter2" not in shown()
    monkeypatch.delenv("https_proxy")
    page.setProperty("section", "downloads")
    page.setProperty("section", "network")
    qtbot.waitUntil(lambda: shown().startswith("Your desktop uses no proxy."))


def test_settings_open_from_the_gear_and_go_back(qtbot: QtBot, session: UiSession) -> None:
    win = window(session)
    downloads = item(win, "downloadsView")
    page = open_settings(qtbot, session)
    qtbot.waitUntil(lambda: not downloads.isVisible())  # the page covers the downloads
    press(qtbot, session, "settingsBack")
    qtbot.waitUntil(lambda: downloads.isVisible() and not page.isVisible())
    QTest.keyClick(win, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)  # Ctrl+,
    qtbot.waitUntil(page.isVisible)
    QTest.keyClick(win, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not page.isVisible())


def test_a_switch_shows_what_is_saved_and_the_default_comes_back(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    open_settings(qtbot, session)
    organise = item(win, "set_downloads_organise")
    row = item(win, "row_downloads_organise")
    reset = next(c for c in row.childItems() if c.objectName() == "resetSetting")
    assert organise.property("checked") is True and not reset.isEnabled()
    press(qtbot, session, "set_downloads_organise")
    qtbot.waitUntil(lambda: organise.property("checked") is False)  # once it's saved
    assert saved(core).downloads.organise is False
    qtbot.waitUntil(reset.isEnabled)
    click(win, reset)
    qtbot.waitUntil(lambda: saved(core).downloads.organise is True)
    qtbot.waitUntil(lambda: organise.property("checked") is True and not reset.isEnabled())


def test_numbers_are_checked_against_the_cores_own_bounds(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    open_settings(qtbot, session)
    field = item(win, "set_downloads_max_simultaneous")
    row = item(win, "row_downloads_max_simultaneous")
    commit(field, "7")
    qtbot.waitUntil(lambda: saved(core).downloads.max_simultaneous == 7)
    qtbot.waitUntil(lambda: in_ui(session, "downloads", "max_simultaneous") == 7)
    commit(field, "50")
    problem = next(t for t in find_all(row, "settingProblem"))
    qtbot.waitUntil(lambda: problem.property("text") == "Must be between 1 and 20.")
    assert saved(core).downloads.max_simultaneous == 7  # nothing saved
    commit(field, "")  # emptied: back to what's saved, no problem
    assert field.property("text") == "7" and problem.property("text") == ""
    open_settings(qtbot, session, "speed")
    limit = item(win, "set_speed_limit_kib_per_s")
    assert limit.property("text") == "" and limit.property("placeholderText") == "No limit"
    commit(limit, "500")
    qtbot.waitUntil(lambda: saved(core).speed.limit_kib_per_s == 500)
    commit(limit, "")  # empty is no limit
    qtbot.waitUntil(lambda: saved(core).speed.limit_kib_per_s == 0)


def test_choices_text_and_the_proxy_address_only_when_it_is_used(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    open_settings(qtbot, session, "behaviour")
    theme = item(win, "set_app_theme")
    assert QMetaObject.invokeMethod(theme, "activated", Q_ARG(int, 2))  # Light (Ash)
    qtbot.waitUntil(lambda: saved(core).app.theme == "light")
    qtbot.waitUntil(lambda: session.theme.property("mode") == "light")  # applied at once
    press(qtbot, session, "themeButton")  # changed elsewhere: the drop-down follows
    qtbot.waitUntil(lambda: theme.property("currentValue") == "dark")
    open_settings(qtbot, session, "network")
    address = item(win, "row_proxy_url")
    assert not address.isVisible()  # only for "This proxy"
    assert QMetaObject.invokeMethod(item(win, "set_proxy_mode"), "activated", Q_ARG(int, 2))
    qtbot.waitUntil(address.isVisible)
    commit(item(win, "set_proxy_url"), "  socks5://127.0.0.1:1080 ")
    qtbot.waitUntil(lambda: saved(core).proxy.url == "socks5://127.0.0.1:1080")
    commit(item(win, "set_advanced_user_agent"), "Mozilla/5.0 (test)")
    qtbot.waitUntil(lambda: saved(core).advanced.user_agent == "Mozilla/5.0 (test)")
    open_settings(qtbot, session, "files")
    videos = item(win, "set_organise_videos")
    assert videos.property("text").startswith("mp4 ")
    assert videos.property("cursorPosition") == 0  # a long list shows its beginning


def test_browser_rules_save_to_the_same_settings_the_extension_reads(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    """Settings → Browser (D58, D68): the extension's rules, here too. The minimum size is
    stored in KiB but read and typed in MB, as the extension's options page shows it."""
    win = window(session)
    open_settings(qtbot, session, "browser")
    size = item(win, "set_browser_min_size_kib")
    assert size.property("text") == "1"  # 1024 KiB
    commit(size, "0,5")
    qtbot.waitUntil(lambda: saved(core).browser.min_size_kib == 512)
    qtbot.waitUntil(lambda: in_ui(session, "browser", "min_size_kib") == 512)
    assert size.property("text") == "0.5"
    when = item(win, "set_browser_when")
    assert QMetaObject.invokeMethod(when, "activated", Q_ARG(int, 1))  # Download with Moltrex
    qtbot.waitUntil(lambda: saved(core).browser.when == "take")
    commit(item(win, "set_browser_never_sites"), "mybank.example")
    qtbot.waitUntil(lambda: saved(core).browser.never_sites == "mybank.example")
    sites = item(win, "set_browser_always_sites")
    row = item(win, "row_browser_always_sites")
    commit(sites, "files.example.org bad_site!")  # each word must be a host name
    problem = next(t for t in find_all(row, "settingProblem"))
    qtbot.waitUntil(lambda: "isn't a website's name" in problem.property("text"))
    assert saved(core).browser.always_sites == ""  # nothing saved


def test_the_browser_connection_check_says_where_each_browser_stands(
    qtbot: QtBot, session: UiSession
) -> None:
    win = window(session)
    open_settings(qtbot, session, "browser")
    summary = item(win, "browserSummary")
    assert not summary.isVisible()  # nothing to say before a check
    scroll_to(qtbot, session, "checkBrowsers")
    press(qtbot, session, "checkBrowsers")
    qtbot.waitUntil(summary.isVisible, timeout=WAIT_MS)

    def state(key: str) -> str:
        line = item(win, f"browserLine_{key}")
        return next(t for t in find_all(line, "browserState")).property("text")

    assert state("firefox") == "Connected now"
    assert state("brave") == "Set up just now"
    assert state("vivaldi").startswith("Can't reach Moltrex")
    assert item(win, "checkBrowsers").isEnabled()  # ready to check again


def test_the_theme_button_is_remembered(qtbot: QtBot, core: CoreRunner, session: UiSession) -> None:
    was_dark = session.theme.property("dark")
    press(qtbot, session, "themeButton")
    qtbot.waitUntil(lambda: saved(core).app.theme == ("light" if was_dark else "dark"))


@pytest.mark.skipif(
    not autostart.supported(), reason="Linux's autostart entry; Windows comes with Phase 3"
)
def test_start_on_login_from_settings(qtbot: QtBot, session: UiSession) -> None:
    win = window(session)
    open_settings(qtbot, session, "behaviour")
    switch = item(win, "set_autostart")
    entry = Path(os.environ["XDG_CONFIG_HOME"]) / "autostart" / "moltrex.desktop"
    assert switch.property("checked") is False
    press(qtbot, session, "set_autostart")
    qtbot.waitUntil(lambda: switch.property("checked") is True)
    assert entry.exists()
    row = item(win, "row_autostart")
    reset = next(c for c in row.childItems() if c.objectName() == "resetSetting")
    qtbot.waitUntil(reset.isEnabled)  # on isn't the default
    click(win, reset)
    qtbot.waitUntil(lambda: not entry.exists() and switch.property("checked") is False)
    press(qtbot, session, "set_autostart")
    qtbot.waitUntil(entry.exists)
    entry.unlink()  # switched off in System Settings meanwhile
    press(qtbot, session, "settingsBack")
    open_settings(qtbot, session, "behaviour")  # opening Settings reads it again
    qtbot.waitUntil(lambda: switch.property("checked") is False)


def test_no_login_switch_where_the_system_has_none(
    qtbot: QtBot, core: CoreRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("moltrex.platform.autostart.supported", lambda: False)
    elsewhere = UiSession(core)
    try:
        open_settings(qtbot, elsewhere, "behaviour")
        win = window(elsewhere)
        assert find(win, "set_autostart") is None
        assert find(win, "set_app_close") is not None
    finally:
        elsewhere.close()


def test_the_download_folder_row(
    qtbot: QtBot, core: CoreRunner, session: UiSession, tmp_path: Path
) -> None:
    win = window(session)
    open_settings(qtbot, session)
    page = item(win, "settingsPage")
    folder = tmp_path / "Saved here"
    page.setProperty(
        "folderProblem",
        session.controller.setDownloadFolder(QUrl.fromLocalFile(str(folder)).toString()),
    )
    qtbot.waitUntil(lambda: saved(core).downloads.folder == str(folder))
    qtbot.waitUntil(lambda: item(win, "downloadFolderText").property("text").endswith("Saved here"))
    row = item(win, "row_folder")
    reset = next(c for c in row.childItems() if c.objectName() == "resetSetting")
    qtbot.waitUntil(reset.isEnabled)
    click(win, reset)
    qtbot.waitUntil(lambda: saved(core).downloads.folder == "")


def test_a_narrow_settings_page_picks_sections_from_a_drop_down(
    qtbot: QtBot, session: UiSession
) -> None:
    win = window(session)
    page = open_settings(qtbot, session)
    assert not item(win, "settingsSection").isVisible()
    win.resize(640, 600)
    qtbot.waitUntil(lambda: item(win, "settingsSection").isVisible())
    # Downloads, Speed, Behaviour, Browser, then Advanced: File types, Connections…
    assert QMetaObject.invokeMethod(item(win, "settingsSection"), "activated", Q_ARG(int, 5))
    qtbot.waitUntil(lambda: page.property("section") == "connections")
    assert item(win, "settingsTitle").property("text") == "Connections"
    press(qtbot, session, "settingsBackCompact")
    qtbot.waitUntil(lambda: not page.isVisible())


def test_in_a_narrow_column_the_control_goes_under_its_words(
    qtbot: QtBot, session: UiSession
) -> None:
    win = window(session)
    open_settings(qtbot, session, "connections")
    field = item(win, "set_connections_per_download")
    row = item(win, "row_connections_per_download")
    beside = row.mapFromItem(field, QPointF(0, 0))
    assert beside.x() > row.width() / 2  # wide: the field sits beside the words
    win.resize(760, 700)  # the section list stays, the column gets narrow
    qtbot.waitUntil(lambda: row.mapFromItem(field, QPointF(0, 0)).x() == 0)
    assert row.mapFromItem(field, QPointF(0, 0)).y() > beside.y() + 20


@pytest.mark.parametrize("size", [(1360, 820), (760, 700), (640, 600)])
@pytest.mark.parametrize(
    "section",
    [
        "downloads",
        "speed",
        "behaviour",
        "browser",
        "files",
        "connections",
        "network",
        "troubleshooting",
    ],
)
def test_every_settings_section_keeps_its_words_inside(
    qtbot: QtBot, session: UiSession, section: str, size: tuple[int, int]
) -> None:
    win = window(session)
    win.resize(*size)
    page = open_settings(qtbot, session, section)
    qtbot.waitUntil(lambda: item(win, "settingsTitle").property("text") != "")
    content = item(win, "settingsContent")
    assert_words_inside(content, content, scrolls=True)
    del page


# --- the tray and closing the window (D44) ---------------------------------------------------


def quits(session: UiSession) -> list[bool]:
    """Record quitApp instead of quitting (a real quit would end the test's event loops)."""
    calls: list[bool] = []
    session.controller.quit_app = lambda: calls.append(True)
    return calls


def tray_call(session: UiSession, name: str, method: str = "triggered") -> None:
    """Click a tray menu item (its `triggered` signal, as the desktop's click sends it), or
    call one of the tray's functions. The tray lives in Shell.qml, beside the window (D55)."""
    found = session.shell.findChild(QObject, name)
    assert found is not None, name
    assert QMetaObject.invokeMethod(found, method)


def test_with_no_tray_closing_the_window_quits(qtbot: QtBot, session: UiSession) -> None:
    win = window(session)
    quit_calls = quits(session)
    assert win.property("hasTray") is False  # offscreen: no tray, so never hide
    win.close()
    qtbot.waitUntil(lambda: quit_calls == [True])
    dialog = win.findChild(QObject, "closeDialog")
    assert dialog is not None and dialog.property("visible") is False  # nothing to ask


def test_the_first_close_asks_then_the_tray_keeps_downloads_going(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    quit_calls = quits(session)
    win.setProperty("hasTray", True)
    dialog = win.findChild(QObject, "closeDialog")
    assert dialog is not None
    add(qtbot, session, core, "fake://h/big.iso")
    win.close()
    qtbot.waitUntil(lambda: dialog.property("opened") is True)
    assert win.isVisible()  # asking, not gone
    assert dialog.property("height") > 100
    assert item(win, "closeText").property("text").startswith("1 download is still going.")
    QTest.keyClick(win, Qt.Key.Key_Escape)  # changed their mind: nothing happens
    qtbot.waitUntil(lambda: dialog.property("visible") is False)
    assert win.isVisible() and quit_calls == []
    win.close()
    qtbot.waitUntil(lambda: dialog.property("opened") is True)
    press(qtbot, session, "closeKeepButton")
    qtbot.waitUntil(lambda: not win.isVisible())  # after the dialog has faded out
    assert dialog.property("visible") is False
    assert quit_calls == []
    settings = lambda: core.call(CoreAPI.get_settings).result(timeout=10)  # noqa: E731
    qtbot.waitUntil(lambda: settings().app.close == "tray")
    qtbot.waitUntil(lambda: session.controller.property("closeAction") == "tray")
    tray_call(session, "tray", "toggle")  # a left click on the icon brings it back
    qtbot.waitUntil(win.isVisible)
    tray = session.shell.findChild(QObject, "tray")
    assert tray is not None
    tray.setProperty("windowShown", True)  # up and in front (offscreen has no focus to give)
    tray_call(session, "tray", "toggle")  # ...and another click puts it away
    qtbot.waitUntil(lambda: not win.isVisible())
    tray_call(session, "tray", "toggle")
    qtbot.waitUntil(win.isVisible)
    win.close()  # remembered: straight to the tray, no question
    qtbot.waitUntil(lambda: not win.isVisible())
    assert dialog.property("visible") is False
    tray_call(session, "trayShow")
    qtbot.waitUntil(win.isVisible)


def test_quitting_from_the_close_dialog_remembers_it_first(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    quit_calls = quits(session)
    win.setProperty("hasTray", True)
    dialog = win.findChild(QObject, "closeDialog")
    assert dialog is not None
    win.close()
    qtbot.waitUntil(lambda: dialog.property("opened") is True)
    assert item(win, "closeText").property("text").startswith("Moltrex can keep working")
    press(qtbot, session, "closeQuitButton")
    qtbot.waitUntil(lambda: quit_calls == [True])
    assert core.call(CoreAPI.get_settings).result(timeout=10).app.close == "quit"
    win.close()  # next time: no question, it quits
    qtbot.waitUntil(lambda: quit_calls == [True, True])


def test_the_tray_menu_and_tooltip(
    qtbot: QtBot, core: CoreRunner, session: UiSession, gate: ThreadGate
) -> None:
    win = window(session)
    quit_calls = quits(session)
    tray = session.shell.findChild(QObject, "tray")
    assert tray is not None
    assert tray.property("tooltip") == "Nothing downloading"
    resume, pause = (session.shell.findChild(QObject, n) for n in ("trayResumeAll", "trayPauseAll"))
    assert resume is not None and pause is not None
    assert not resume.property("enabled") and not pause.property("enabled")
    job = add(qtbot, session, core, "fake://h/big.iso")
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.RUNNING, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: tray.property("tooltip").startswith("1 downloading · "))
    assert pause.property("enabled")
    tray_call(session, "trayPauseAll")
    qtbot.waitUntil(lambda: state(session, job.id) is JobState.PAUSED, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: resume.property("enabled") is True)
    assert tray.property("tooltip") == "1 paused"
    tray_call(session, "trayResumeAll")
    qtbot.waitUntil(lambda: state(session, job.id) is not JobState.PAUSED, timeout=WAIT_MS)
    win.hide()
    tray_call(session, "trayAdd")  # from the tray: the window comes up with the Add dialog
    qtbot.waitUntil(lambda: win.isVisible() and dialog(session).property("opened") is True)
    tray_call(session, "trayQuit")
    assert quit_calls == [True]
    gate.set()


def test_a_login_start_still_shows_the_window_when_there_is_no_tray(
    qtbot: QtBot, core: CoreRunner
) -> None:
    hidden = UiSession(core, background=True)  # offscreen: no tray
    try:
        assert hidden.shell.property("hasTray") is False
        qtbot.waitUntil(lambda: hidden.window is not None and hidden.window.isVisible())
    finally:
        hidden.close()


def test_a_login_start_with_a_tray_builds_no_window_until_asked(
    qtbot: QtBot, core: CoreRunner
) -> None:
    """D55: creating a window, even hidden, loads the GPU drivers (~70 MB), so waiting in the
    tray builds none. The tray's Show, a second launch or "Add link…" builds it."""
    for ask in ("tray", "second launch", "add"):
        waiting = UiSession(core, background=True, tray=True)
        try:
            qtbot.waitUntil(lambda s=waiting: s.model.loaded, timeout=WAIT_MS)
            qtbot.wait(100)
            assert waiting.window is None, ask  # just the tray
            assert waiting.errors == []
            if ask == "tray":
                tray_call(waiting, "trayShow")
            elif ask == "second launch":
                waiting.controller.request_show()
            else:
                tray_call(waiting, "trayAdd")
            qtbot.waitUntil(lambda s=waiting: s.window is not None and s.window.isVisible())
            if ask == "add":
                qtbot.waitUntil(lambda s=waiting: dialog(s).property("opened") is True)
            first = waiting.window
            waiting.controller.request_show()  # built once, then kept
            assert waiting.window is first
            assert waiting.errors == []
        finally:
            waiting.close()


def test_the_window_runs_until_closed_and_lends_its_show_hook(
    qtbot: QtBot, core: CoreRunner
) -> None:
    del qtbot
    hooks: list[Callable[[str], None] | None] = []
    shown: list[bool] = []
    gave_up: list[bool] = []

    def close_everything() -> None:
        for each in QGuiApplication.topLevelWindows():
            shown.append(each.isVisible())
            each.close()

    def give_up() -> None:  # a hang fails in seconds: Qt's loop never lets pytest-timeout in
        gave_up.append(True)
        QGuiApplication.quit()

    guard = QTimer()
    guard.setSingleShot(True)
    guard.setInterval(10_000)
    guard.timeout.connect(give_up)

    def on_show(hook: Callable[[str], None] | None) -> None:
        hooks.append(hook)
        if hook is not None:
            hook("")  # a second launch asks for the window...
            QTimer.singleShot(200, close_everything)  # ...then the user closes it
            guard.start()

    askers: list[object] = []
    try:
        assert run_window(core, on_show, on_asker=askers.append) == 0
    finally:
        guard.stop()  # never let it quit a later test's loop
    assert gave_up == []
    assert True in shown
    assert 16 in {size.width() for size in QGuiApplication.windowIcon().availableSizes()}
    assert len(hooks) == 2
    assert callable(hooks[0])
    assert hooks[1] is None  # taken back once the window is gone
    assert len(askers) == 2 and isinstance(askers[0], Questions)  # the browser's questions (D57)
    assert askers[1] is None


def test_a_narrow_window_gives_the_list_the_room_until_a_download_is_picked(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    win = window(session)
    win.resize(1000, 760)
    panel = item(win, "inspectorPanel")
    a = add(qtbot, session, core, "fake://h/alpha.iso")
    qtbot.waitUntil(lambda: panel.height() == 0 and not panel.isVisible())  # nothing to show
    jobs = item(win, "jobList")
    full = jobs.height()
    click(win, row_of(session, a.id))
    qtbot.waitUntil(lambda: inspector_name(session) == "alpha.iso")
    graph = item(win, "speedGraph")
    qtbot.waitUntil(lambda: panel.height() == 320)  # slid up, at most half the window
    qtbot.waitUntil(lambda: graph.height() == 48)  # the chart folds to its strip to make room
    assert not item(win, "showGraph").isVisible()  # and offers no button that can't work
    assert jobs.height() > full - 320  # the list kept more than it gave
    press(qtbot, session, "closeInspector")
    qtbot.waitUntil(lambda: panel.height() == 0)
    qtbot.waitUntil(lambda: graph.height() == 128)  # room again: the chart is back
    assert win.property("selectedId") == ""
    click(win, row_of(session, a.id))
    qtbot.waitUntil(lambda: panel.height() == 320)
    QTest.keyClick(win, Qt.Key.Key_Escape)  # the list has the focus after a click
    qtbot.waitUntil(lambda: panel.height() == 0)
    win.resize(800, 500)
    click(win, row_of(session, a.id))
    body = panel.parentItem()
    assert body is not None and body.height() < 640  # a short window: half is under 320
    qtbot.waitUntil(lambda: panel.height() == round(body.height() / 2))
    win.resize(1360, 820)
    qtbot.waitUntil(lambda: panel.width() == 340 and panel.height() > 600)  # wide again
    assert not item(win, "closeInspector").isVisible()


def test_a_cramped_window_folds_the_sidebar_away(qtbot: QtBot, session: UiSession) -> None:
    win = window(session)
    sidebar = item(win, "sidebar")
    assert sidebar.x() == 0
    win.resize(760, 700)
    qtbot.waitUntil(lambda: sidebar.x() == -sidebar.width())
    press(qtbot, session, "filtersButton")
    qtbot.waitUntil(lambda: sidebar.x() == 0)
    press(qtbot, session, "nav_paused")  # picking a filter closes it again
    qtbot.waitUntil(lambda: sidebar.x() == -sidebar.width())
    assert session.jobs.property("group") == "paused"


def test_the_keyboard_moves_the_selection_and_space_pauses(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    a = add(qtbot, session, core, "fake://h/first.iso")
    b = add(qtbot, session, core, "fake://h/second.iso")
    qtbot.waitUntil(lambda: state(session, b.id) is JobState.RUNNING, timeout=WAIT_MS)
    assert inspector_name(session) == ""  # downloads arriving don't pick anything
    win = window(session)
    item(win, "jobList").forceActiveFocus()
    QTest.keyClick(win, Qt.Key.Key_Down)
    qtbot.waitUntil(lambda: inspector_name(session) == "first.iso")
    QTest.keyClick(win, Qt.Key.Key_Down)
    qtbot.waitUntil(lambda: inspector_name(session) == "second.iso")
    QTest.keyClick(win, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: state(session, b.id) is JobState.PAUSED, timeout=WAIT_MS)
    QTest.keyClick(win, Qt.Key.Key_Space)  # and again: it goes on
    qtbot.waitUntil(lambda: state(session, b.id) is not JobState.PAUSED, timeout=WAIT_MS)
    QTest.keyClick(win, Qt.Key.Key_Up)
    qtbot.waitUntil(lambda: inspector_name(session) == "first.iso")
    QTest.keyClick(win, Qt.Key.Key_Up)  # already at the top: it stays put
    qtbot.wait(100)
    assert inspector_name(session) == "first.iso"
    assert state(session, a.id) is not None


# --- the app icon (D47, D48) ------------------------------------------------------------------


def test_the_header_and_the_tray_show_the_app_icon(qtbot: QtBot, session: UiSession) -> None:
    win = window(session)
    mark = item(win, "logoMark")
    qtbot.waitUntil(lambda: mark.property("paintedWidth") > 0)  # loaded, not an error
    assert mark.property("source").toString().endswith("images/moltrex-small.svg")
    tray = session.shell.findChild(QObject, "tray")
    assert tray is not None
    engine = session.engine
    shown = QQmlExpression(engine.contextForObject(tray), tray, "icon.source").evaluate()[0]
    assert shown == tray.property("iconFile")  # what the panel gets
    source = QUrl(tray.property("iconFile"))
    assert source.toString().endswith("images/moltrex-small.svg")
    assert Path(source.toLocalFile()).is_file()


def test_the_window_icon_has_a_drawing_for_each_size() -> None:
    icon = app_icon()
    sizes = {s.width() for s in icon.availableSizes()}
    assert {16, 22, 24, 32, 48, 64, 128, 256} <= sizes
    for size in (16, 256):
        image = icon.pixmap(size, size).toImage()
        assert image.width() == size
        assert image.pixelColor(size // 2, size * 3 // 4).alpha() > 200  # the cone, not empty
    # 16 px is the bolder drawing: its rim reaches the corners the detailed one leaves empty
    assert icon.pixmap(16, 16).toImage() == render(source_for(16), 16)
    assert source_for(16) != source_for(256)


# --- the waiting line's order -----------------------------------------------------------------


def test_a_waiting_download_moves_up_and_down_the_line(
    qtbot: QtBot, core: CoreRunner, session: UiSession
) -> None:
    """One runs (max one at a time), three wait: pick the last, "Start next" puts it first in
    line, Ctrl+Down and the ↑ button walk it back; the inspector stays put while it moves."""
    core.call(CoreAPI.update_settings, {"downloads": {"max_simultaneous": 1}}).result(timeout=10)
    jobs = [add(qtbot, session, core, f"fake://h/{n}.bin") for n in ("run", "a", "b", "c")]
    run, a, b, c = (j.id for j in jobs)
    qtbot.waitUntil(lambda: state(session, run) is JobState.RUNNING, timeout=WAIT_MS)
    win = window(session)
    click(win, row_of(session, c))
    qtbot.waitUntil(lambda: inspector_name(session) == "c.bin")
    place = item(win, "queuePlace")
    assert place.property("text") == "2 downloads will start before it"
    assert not item(win, "moveDownButton").isEnabled()  # last in line

    press(qtbot, session, "startNextButton")
    qtbot.waitUntil(lambda: session.model.waiting_ids() == [c, a, b], timeout=WAIT_MS)
    qtbot.waitUntil(lambda: place.property("text").startswith("Next in line"))
    assert find(win, "queuePlace") is place  # moved, not rebuilt
    assert not item(win, "startNextButton").isVisible()
    assert not item(win, "moveUpButton").isEnabled()

    QTest.keyClick(win, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: session.model.waiting_ids() == [a, c, b], timeout=WAIT_MS)
    press(qtbot, session, "moveDownButton")
    qtbot.waitUntil(lambda: session.model.waiting_ids() == [a, b, c], timeout=WAIT_MS)
    QTest.keyClick(win, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: session.model.waiting_ids() == [a, c, b], timeout=WAIT_MS)
    queue = [j.id for j in core.call(CoreAPI.list_jobs).result(timeout=10)]
    assert queue == [run, a, c, b]  # the core's order, saved
    assert inspector_name(session) == "c.bin"  # still the one picked
    # A plain arrow picks the row above c where c is now (row 2), not above the row it was
    # picked at (3): the list asks where the picked download is rather than trusting its own
    # index, which a re-sort doesn't move. (The arrows are the list's, so focus it first.)
    list_view = item(win, "jobList")
    list_view.forceActiveFocus()
    qtbot.waitUntil(list_view.hasActiveFocus)
    QTest.keyClick(win, Qt.Key.Key_Up)
    qtbot.waitUntil(lambda: inspector_name(session) == "a.bin")


# --- the window's size between runs -----------------------------------------------------------


def test_the_window_opens_at_the_size_it_was_closed_at(
    qtbot: QtBot, core: CoreRunner, tmp_path: Path
) -> None:
    size_file = tmp_path / "window.json"
    save_size(size_file, WindowSize(1000, 700))
    first = UiSession(core, size_file=size_file)
    try:
        win = window(first)
        qtbot.waitUntil(win.isVisible)
        assert (win.width(), win.height()) == (1000, 700)
        win.resize(1100, 750)  # the user drags its edge
        qtbot.waitUntil(lambda: (win.width(), win.height()) == (1100, 750))
    finally:
        first.close()
    assert load_size(size_file) == WindowSize(1100, 750, maximized=False)

    second = UiSession(core, size_file=size_file)  # the next run
    try:
        win = window(second)
        qtbot.waitUntil(win.isVisible)
        assert (win.width(), win.height()) == (1100, 750)
        win.setProperty("hasTray", True)
        win.resize(1200, 800)
        qtbot.waitUntil(lambda: win.width() == 1200)
        win.hide()  # off to the tray: saved now, in case the session ends without a goodbye
        assert load_size(size_file) == WindowSize(1200, 800, maximized=False)
    finally:
        second.close()


def test_a_maximized_window_comes_back_maximized_and_keeps_its_normal_size(
    qtbot: QtBot, core: CoreRunner, tmp_path: Path
) -> None:
    size_file = tmp_path / "window.json"
    save_size(size_file, WindowSize(900, 650, maximized=True))
    session = UiSession(core, size_file=size_file)
    try:
        win = window(session)
        qtbot.waitUntil(lambda: bool(win.windowStates() & Qt.WindowState.WindowMaximized))
        assert win.isVisible()
    finally:
        session.close()
    # Still maximized, and un-maximizing next time goes back to 900x650, not screen size.
    assert load_size(size_file) == WindowSize(900, 650, maximized=True)
