# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers for the Qt tests."""

from __future__ import annotations

from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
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
        shiboken6.delete(self.engine)  # the scene goes now, like UiSession.close


def click(window: QQuickWindow, item: QQuickItem) -> None:
    """A real left click in the middle of `item`, through Qt's input handling (so the QML
    handlers and bindings run exactly as for a user)."""
    centre = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)


def find(window: QQuickWindow, name: str) -> QQuickItem | None:
    """The item called `name`, searched through the *visual* tree: items a Repeater or a view
    makes (sidebar entries, the inspector, rows) aren't QObject children, so `findChild`
    misses them. Popups live in the window's overlay, which is in this tree too."""
    stack = [window.contentItem()]
    while stack:
        current = stack.pop()
        if current.objectName() == name:
            return current
        stack.extend(current.childItems())
    return None


def item(window: QQuickWindow, name: str) -> QQuickItem:
    found = find(window, name)
    assert found is not None, f"no item named {name!r}"
    return found
