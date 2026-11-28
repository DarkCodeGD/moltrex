# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers for the Qt tests."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from pytestqt.wait_signal import SignalBlocker

from moltrex.ui.window import QML_DIR, theme_of


def args(blocker: SignalBlocker) -> list[Any]:
    """What the awaited signal carried (pytest-qt types it as Optional until it fires)."""
    assert blocker.args is not None, "the signal never fired"
    return blocker.args


class Qml:
    """A QML engine set up like the app's (our module, our Theme), holding one test scene."""

    def __init__(self, source: str, *, motion_scale: float = 1.0) -> None:
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(str(QML_DIR))
        self.errors: list[str] = []
        self.engine.warnings.connect(lambda ws: self.errors.extend(w.toString() for w in ws))
        self.theme = theme_of(self.engine)
        self.theme.set_motion_scale(motion_scale)
        self.engine.loadData(source.encode(), QUrl("file:///test.qml"))
        roots = self.engine.rootObjects()
        assert roots, self.errors
        self.root = roots[0]

    def find(self, name: str) -> QObject:
        found = self.root.findChild(QObject, name)
        assert found is not None, f"no object named {name!r}"
        return found

    def singleton(self, uri: str, name: str) -> QObject:
        found = self.engine.singletonInstance(uri, name)
        assert isinstance(found, QObject)
        return found

    def close(self) -> None:
        for root in self.engine.rootObjects():
            root.deleteLater()
