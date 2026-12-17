# SPDX-License-Identifier: GPL-3.0-or-later
"""A Moltrex that quits for real, run by test_quit.py in a process of its own (inside pytest a
real quit would end the tests' own event loops, so every other test swaps in a fake one).

    python -m tests.ui.quit_child <app.close> <window> <question> <how>

Prints "quitting" just before it's told to quit and "stopped" once everything is put away.
"""

from __future__ import annotations

import os
import signal
import sys
from collections.abc import Callable

from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QGuiApplication

from moltrex.app import open_core
from moltrex.browser.question import Answer, Question
from moltrex.core.api import CoreAPI
from moltrex.core.settings import Settings
from moltrex.platform import paths
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.ui import window
from moltrex.ui.window import UiSession

ISO = Question(
    key="s1:2",
    url="https://mirror.lumen-linux.example/44/Lumen-44.iso",
    filename="Lumen-44.iso",
    size=2_400_000_000,
    site="lumen-linux.example",
    browser="firefox",
)


def say(word: str) -> None:
    sys.stdout.write(word + "\n")
    sys.stdout.flush()


def when(ready: Callable[[], bool], then: Callable[[], None]) -> None:
    """Run `then` on the Qt thread once `ready()`."""
    if ready():
        then()
    else:
        QTimer.singleShot(20, lambda: when(ready, then))


def main(close: str, shown: str, question: str, how: str) -> int:
    app = QGuiApplication([])
    core = open_core(SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME), Settings(), backends=[])
    core.start()
    core.call(CoreAPI.update_settings, {"app": {"close": close}}).result(timeout=10)
    made: list[UiSession] = []
    answers: list[Answer] = []

    def with_tray(*args: object, **options: object) -> UiSession:
        made.append(UiSession(*args, **options, tray=True))  # type: ignore[arg-type]
        return made[0]

    def question_shown() -> bool:
        asking = made[0].shell.property("questionWindow")
        return asking is not None and asking.isVisible()

    def ask() -> None:
        session = made[0]
        if shown == "hidden":
            assert session.window is not None
            session.window.hide()
        if question == "none":
            leave()
            return
        session.questions.ask(ISO, answers.append)
        when(question_shown, answer if question == "answered" else leave)

    def answer() -> None:
        made[0].questions.dismiss()
        when(lambda: not question_shown(), leave)

    def leave() -> None:
        session = made[0]
        say("quitting")
        if how == "tray":
            item = session.shell.findChild(QObject, "trayQuit")
            assert item is not None
            QMetaObject.invokeMethod(item, "triggered")
        elif how == "signal":
            os.kill(os.getpid(), signal.SIGTERM)
        else:
            assert session.window is not None
            session.window.close()

    window.UiSession = with_tray  # type: ignore[assignment,misc]

    def settled() -> bool:
        return (
            bool(made)
            and made[0].model.loaded
            and made[0].controller.property("closeAction") == close
        )

    QTimer.singleShot(0, lambda: when(settled, ask))
    code = window.run_window(core, lambda _hook: None, background=shown == "never")
    core.stop()
    assert made[0].errors == [], made[0].errors
    assert [a.moltrex for a in answers] == ([] if question == "none" else [False])
    say("stopped")
    del app
    return code


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
