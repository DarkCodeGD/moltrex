# SPDX-License-Identifier: GPL-3.0-or-later
"""The window against the real core, drawn offscreen (D40). Phase 2's smoke test."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from pytestqt.qtbot import QtBot

from moltrex.app import open_core
from moltrex.core.api import CoreAPI
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui.models import Role
from moltrex.ui.window import UiSession, run_window
from tests.fakes import FakeDownloader

WAIT_MS = 15_000


@pytest.fixture
def core(isolated_home: object) -> Iterator[CoreRunner]:
    del isolated_home
    runner = open_core(
        SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME),
        Settings(),
        backends=[FakeDownloader(b"moltrex" * 1000)],
    )
    runner.start()
    yield runner
    runner.stop()


def test_the_window_builds_and_mirrors_the_core(qtbot: QtBot, core: CoreRunner) -> None:
    first = core.call(CoreAPI.add, "fake://h/before.bin").result(timeout=10)
    session = UiSession(core)
    try:
        assert session.ok, session.errors
        assert session.errors == []
        qtbot.waitUntil(lambda: session.model.loaded, timeout=WAIT_MS)
        assert session.model.job(first.id) is not None

        later = core.call(CoreAPI.add, "fake://h/after.bin").result(timeout=10)
        qtbot.waitUntil(lambda: session.model.job(later.id) is not None, timeout=WAIT_MS)

        def both_done() -> bool:
            states = [
                session.model.data(session.model.index(i, 0), Role.STATE_KEY)
                for i in range(session.model.rowCount())
            ]
            return states == ["done", "done"]

        qtbot.waitUntil(both_done, timeout=WAIT_MS)
        assert session.controller.doneCount == 2
    finally:
        session.close()


def test_the_window_runs_until_closed_and_lends_its_show_hook(
    qtbot: QtBot, core: CoreRunner
) -> None:
    del qtbot
    hooks: list[Callable[[], None] | None] = []
    shown: list[bool] = []
    gave_up: list[bool] = []

    def close_everything() -> None:
        for window in QGuiApplication.topLevelWindows():
            shown.append(window.isVisible())
            window.close()

    def give_up() -> None:  # a hang fails in seconds: Qt's loop never lets pytest-timeout in
        gave_up.append(True)
        QGuiApplication.quit()

    guard = QTimer()
    guard.setSingleShot(True)
    guard.setInterval(10_000)
    guard.timeout.connect(give_up)

    def on_show(hook: Callable[[], None] | None) -> None:
        hooks.append(hook)
        if hook is not None:
            hook()  # a second launch asks for the window...
            QTimer.singleShot(200, close_everything)  # ...then the user closes it
            guard.start()

    try:
        assert run_window(core, on_show) == 0
    finally:
        guard.stop()  # never let it quit a later test's loop
    assert gave_up == []
    assert True in shown
    assert len(hooks) == 2
    assert callable(hooks[0])
    assert hooks[1] is None  # taken back once the window is gone
