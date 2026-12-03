# SPDX-License-Identifier: GPL-3.0-or-later
"""Every word on screen goes through tr() (D54), proven with a pseudo-translation.

`translations/moltrex.ts` is built into a test language where every string reads `⟦the
English⟧`. The real window then opens in it, in each state worth seeing, and every visible text
is read: one with letters but no `⟦` reached the screen without being translated, whether it
came from QML, the UI's Python or the core. Data is left alone: file names, hosts, paths,
dates and numbers aren't words to translate.
"""

from __future__ import annotations

import contextlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QMetaObject, QObject, QTranslator
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem, QQuickWindow
from pytestqt.qtbot import QtBot

from moltrex.app import open_core
from moltrex.core.api import CoreAPI
from moltrex.core.failures import ErrorKind
from moltrex.core.job import JobState, SiteLogin
from moltrex.core.organise import CATEGORIES
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings, to_document
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui.window import UiSession
from tests.fakes import FakeDownloader, ThreadGate
from tests.test_translations import scripts
from tests.ui.qt import click, item
from tests.ui.test_window import WAIT_MS, add, open_settings, press, row_of, state, window

OPEN, SHUT = "⟦", "⟧"


def pseudo_ts(template: Path, target: Path) -> None:
    """The template with every string "translated" to ⟦itself⟧ (each plural form too)."""
    tree = ET.parse(template)  # noqa: S314 - our own file
    root = tree.getroot()
    root.set("language", "de")  # any language with plurals: two forms
    for message in root.iter("message"):
        source = message.findtext("source") or ""
        translation = message.find("translation")
        assert translation is not None
        translation.attrib.pop("type", None)
        if message.get("numerus") == "yes":
            for form in list(translation):
                translation.remove(form)
            for _ in range(2):
                ET.SubElement(translation, "numerusform").text = OPEN + source + SHUT
        else:
            translation.text = OPEN + source + SHUT
    tree.write(target, encoding="utf-8", xml_declaration=True)


@pytest.fixture(scope="module")
def pseudo_qm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("pseudo")
    tool = scripts()
    template = folder / "moltrex.ts"
    tool.extract(template)  # from the code as it is now, not the committed copy
    pseudo_ts(template, folder / "moltrex_pseudo.ts")
    tool.release(folder / "moltrex_pseudo.ts", folder / "moltrex_pseudo.qm")
    return folder / "moltrex_pseudo.qm"


@pytest.fixture
def pseudo(qtbot: QtBot, pseudo_qm: Path) -> Iterator[None]:
    del qtbot
    translator = QTranslator()
    assert translator.load(str(pseudo_qm))
    assert QCoreApplication.installTranslator(translator)
    yield
    QCoreApplication.removeTranslator(translator)


# --- reading the screen ----------------------------------------------------------------------

# Data, not words: paths, file names and hosts (a "/" or a dot between letters), dates and
# times, numbers. What's left of a text once these go must be nothing, or translated.
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?:\s?[AP]M)?\b")
_DATA = re.compile(
    r"[~\w.-]*/[\w./~-]*"  # paths and links
    r"|\b[\w-]+(?:\.[\w-]+)+\b"  # file names, hosts
    r"|[\d\s.,:;%·/()\-+]+"  # numbers and punctuation
)

#: The category names are the folders on disk ("Videos"), which aren't translated yet (D54).
FOLDERS = frozenset(CATEGORIES.values())


def shown(item_: QQuickItem) -> bool:
    current: QQuickItem | None = item_
    while current is not None:
        if not current.isVisible() or current.opacity() <= 0:
            return False
        current = current.parentItem()
    return True


def texts_on_screen(win: QQuickWindow) -> list[tuple[str, str]]:
    """(class, text) for every visible piece of text, popups included."""
    found: list[tuple[str, str]] = []
    stack = [win.contentItem()]
    while stack:
        current = stack.pop()
        stack.extend(current.childItems())
        name = current.metaObject().className()
        if not name.startswith(("QQuickText", "QQuickTextInput", "QQuickTextEdit")):
            continue
        text = current.property("text")
        if isinstance(text, str) and text.strip() and shown(current):
            found.append((current.objectName() or name, text))
    return found


def untranslated(win: QQuickWindow, data: set[str]) -> list[str]:
    """Texts on screen that hold a word no translation touched."""
    missed: list[str] = []
    for where, text in texts_on_screen(win):
        if OPEN in text:
            continue  # translated (the values filled into it are data)
        rest = text
        for value in sorted(data, key=len, reverse=True):
            rest = rest.replace(value, " ")
        rest = _DATA.sub(" ", _TIME.sub(" ", rest))
        if re.search(r"[A-Za-z]{2}", rest):
            missed.append(f"{where}: {text!r}")
    return missed


def assert_all_translated(win: QQuickWindow, data: Iterable[str] = ()) -> None:
    missed = untranslated(win, {"Moltrex", *FOLDERS, *data})
    assert not missed, "on screen without tr():\n" + "\n".join(missed)


def assert_in_pseudo(win: QQuickWindow, name: str) -> None:
    text = str(item(win, name).property("text"))
    assert text.startswith(OPEN) and text.endswith(SHUT), text


def show(win: QQuickWindow, name: str) -> QObject:
    popup = win.findChild(QObject, name)
    assert popup is not None, name
    assert QMetaObject.invokeMethod(popup, "open")
    return popup


# --- the scenes ------------------------------------------------------------------------------


@contextlib.contextmanager
def session_with(qtbot: QtBot, backend: FakeDownloader) -> Iterator[tuple[UiSession, CoreRunner]]:
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME), Settings(), backends=[backend]
    )
    runner.start()
    made = UiSession(runner)
    try:
        assert made.ok, made.errors
        qtbot.waitUntil(lambda: made.model.loaded, timeout=WAIT_MS)
        yield made, runner
        assert made.errors == [], made.errors
    finally:
        made.close()
        runner.stop()


def settled(qtbot: QtBot, win: QQuickWindow) -> None:
    """Let animations finish and a frame draw, so what's read is what a person would see."""
    qtbot.wait(700)
    with qtbot.waitSignal(win.frameSwapped, timeout=WAIT_MS):
        win.update()


@pytest.mark.usefixtures("pseudo", "isolated_home")
def test_the_first_run_and_the_add_dialog_are_translated(qtbot: QtBot) -> None:
    with session_with(qtbot, FakeDownloader(b"x")) as (session, _core):
        win = window(session)
        qtbot.waitUntil(lambda: item(win, "welcomeCard").isVisible(), timeout=WAIT_MS)
        settled(qtbot, win)
        assert_all_translated(win)
        assert_in_pseudo(win, "welcomeWhere")

        clipboard = QGuiApplication.clipboard()
        assert clipboard is not None
        clipboard.setText("https://example.com/a.iso\nnot a link\nhttps://example.com/b.iso")
        press(qtbot, session, "addLinkButton")
        settled(qtbot, win)
        assert_all_translated(win, {"https:", "magnet:"})
        assert_in_pseudo(win, "scanText")


@pytest.mark.usefixtures("pseudo", "isolated_home")
def test_the_list_and_a_failed_download_are_translated(qtbot: QtBot) -> None:
    failing = FakeDownloader(b"x" * 100, fail_at=0, retryable=False, fail_kind=ErrorKind.DISK_FULL)
    with session_with(qtbot, failing) as (session, core):
        broken = add(qtbot, session, core, "fake://files.example.com/broken.bin")
        qtbot.waitUntil(lambda: state(session, broken.id) is JobState.FAILED, timeout=WAIT_MS)
        win = window(session)
        press_row(qtbot, session, broken.id)
        qtbot.waitUntil(lambda: item(win, "fixButton").isVisible(), timeout=WAIT_MS)
        settled(qtbot, win)
        assert_all_translated(win, {"broken.bin", "BIN", "files.example.com"})
        assert_in_pseudo(win, "fixButton")


@pytest.mark.usefixtures("pseudo", "isolated_home")
def test_downloads_running_paused_and_finished_are_translated(qtbot: QtBot) -> None:
    gate = ThreadGate()
    with session_with(qtbot, FakeDownloader(b"moltrex" * 1000, gate=gate)) as (session, core):
        running = add(qtbot, session, core, "fake://h.example.com/running.iso")
        paused = add(qtbot, session, core, "fake://h.example.com/paused.iso")
        core.call(CoreAPI.pause, paused.id).result(timeout=10)
        qtbot.waitUntil(lambda: state(session, paused.id) is JobState.PAUSED, timeout=WAIT_MS)
        win = window(session)
        press_row(qtbot, session, running.id)
        settled(qtbot, win)
        data = {"running.iso", "paused.iso", "ISO", "h.example.com"}
        assert_all_translated(win, data)

        gate.set()
        qtbot.waitUntil(lambda: state(session, running.id) is JobState.DONE, timeout=WAIT_MS)
        settled(qtbot, win)
        assert_all_translated(win, data)

        show(win, "clearHistoryDialog")
        settled(qtbot, win)
        assert_all_translated(win, data)
        assert_in_pseudo(win, "clearHistoryText")


@pytest.mark.usefixtures("pseudo", "isolated_home")
@pytest.mark.parametrize(
    "section",
    ["downloads", "speed", "behaviour", "files", "connections", "network", "troubleshooting"],
)
def test_every_settings_section_is_translated(qtbot: QtBot, section: str) -> None:
    with session_with(qtbot, FakeDownloader(b"x")) as (session, _core):
        win = window(session)
        open_settings(qtbot, session, section)
        settled(qtbot, win)
        # The file types section lists extensions: data, like file names.
        extensions = " ".join(map(str, to_document(Settings())["organise"].values())).split()
        assert_all_translated(win, extensions)
        assert_in_pseudo(win, "settingsTitle")


@pytest.mark.usefixtures("pseudo", "isolated_home")
def test_the_close_and_sign_in_dialogs_are_translated(qtbot: QtBot) -> None:
    login = SiteLogin("fake://h", "alice", "pw")
    with session_with(qtbot, FakeDownloader(b"x", needs_login=login)) as (session, core):
        win = window(session)
        close_dialog = show(win, "closeDialog")
        settled(qtbot, win)
        assert_all_translated(win)
        assert_in_pseudo(win, "closeText")
        assert QMetaObject.invokeMethod(close_dialog, "close")

        sign_in = win.findChild(QObject, "signInDialog")
        assert sign_in is not None
        add(qtbot, session, core, "fake://h/members.zip")
        qtbot.waitUntil(lambda: sign_in.property("opened") is True, timeout=WAIT_MS)
        item(win, "signInUser").setProperty("text", "alice")
        item(win, "signInPassword").setProperty("text", "wrong")
        click(win, item(win, "signInButton"))
        qtbot.waitUntil(lambda: item(win, "signInProblem").isVisible(), timeout=WAIT_MS)
        settled(qtbot, win)
        assert_all_translated(win, {"members.zip", "ZIP", "alice"})
        assert_in_pseudo(win, "signInProblem")


def press_row(qtbot: QtBot, session: UiSession, job_id: str) -> None:
    click(window(session), row_of(session, job_id))
    qtbot.waitUntil(lambda: session.selected.rowCount() == 1, timeout=WAIT_MS)


# --- the checker itself ----------------------------------------------------------------------


def test_the_checker_tells_words_from_data() -> None:
    def left(text: str, data: frozenset[str] = frozenset()) -> bool:
        rest = text
        for value in data:
            rest = rest.replace(value, " ")
        return bool(re.search(r"[A-Za-z]{2}", _DATA.sub(" ", _TIME.sub(" ", rest))))

    assert not left("~/Downloads/Videos")
    assert not left("Fedora-KDE-41.x86_64.iso · download.fedoraproject.org")
    assert not left("2.40 · 62% · 12/3/26 2:31 PM")
    assert not left("BIN", frozenset({"BIN"}))
    assert left("Pause all")
    assert left("Peak 18.4")
