# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings → Browser's "Check browser connection" (D68): each browser that has run on this
account, whether it can reach Moltrex, and whether its extension is talking to Moltrex now.

    QML ── check() ──► a thread of its own: the checker (browser/reach.py, from app.py)
                                             reads and may repair a few small files
    lines, summary ◄── back on the Qt thread ◄┘

The Qt thread does no disk I/O (golden rule 2), so the check runs elsewhere. The words are
the window's own (golden rule 6): states, never file names or error codes.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import QObject, Qt, Signal, Slot

from moltrex.browser.reach import Reach
from moltrex.platform.native_messaging import State
from moltrex.ui.words import translate

log = logging.getLogger(__name__)

#: The check, from the composition root: every browser that has run here, or None when
#: Moltrex's browser helper (moltrex-nmhost) isn't installed with it.
Checker = Callable[[], "list[Reach] | None"]


class _Failed:
    """The check raised: the log has why."""


class BrowserCheck(QObject):
    changed = Signal()
    _done = Signal(object)  # list[Reach] | _Failed | None, from the check's thread

    def __init__(self, checker: Checker | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._checker = checker
        self._busy = False
        self._lines: list[dict[str, str]] = []
        self._summary = ""
        self._checked = False
        self._done.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    @Slot()
    def check(self) -> None:
        """Start a check, unless one is running (or there's nothing to check with)."""
        if self._busy or self._checker is None:
            return
        self._busy = True
        self.changed.emit()
        threading.Thread(target=self._work, name="moltrex-browser-check", daemon=True).start()

    def _work(self) -> None:
        checker = self._checker
        if checker is None:  # check() never starts one without it
            return
        try:
            result: list[Reach] | _Failed | None = checker()
        except Exception:
            log.exception("Checking the browsers failed")
            result = _Failed()
        try:
            self._done.emit(result)
        except RuntimeError:  # the window closed while it ran: nobody to tell
            log.debug("The browser check finished after the window closed")

    @Slot(object)
    def _finish(self, result: list[Reach] | _Failed | None) -> None:
        self._busy = False
        self._checked = True
        self._lines = [] if not isinstance(result, list) else [_line(r) for r in result]
        self._summary = _summary(result)
        self.changed.emit()

    def _get_busy(self) -> bool:
        return self._busy

    def _get_checked(self) -> bool:
        return self._checked

    def _get_lines(self) -> list[dict[str, str]]:
        return self._lines

    def _get_summary(self) -> str:
        return self._summary

    def _get_available(self) -> bool:
        return self._checker is not None

    busy = QtProperty(bool, _get_busy, notify=changed)
    #: A check has finished at least once (before that, the page shows only the button).
    checked = QtProperty(bool, _get_checked, notify=changed)
    #: One per browser: name, text ("Connected now"), tone ("connected", "ready", "problem").
    lines = QtProperty(list, _get_lines, notify=changed)
    summary = QtProperty(str, _get_summary, notify=changed)
    #: False where Moltrex can't reach browsers at all (no native messaging on this system).
    available = QtProperty(bool, _get_available, constant=True)


def _line(reach: Reach) -> dict[str, str]:
    if reach.state is not State.READY:
        text = translate(
            "BrowserCheck", "Can't reach Moltrex: its settings folder can't be written"
        )
        tone = "problem"
    elif reach.connected:
        text, tone = translate("BrowserCheck", "Connected now"), "connected"
    elif reach.repaired:
        text, tone = translate("BrowserCheck", "Set up just now"), "ready"
    else:
        text, tone = translate("BrowserCheck", "Ready"), "ready"
    return {"key": reach.key, "name": reach.name, "text": text, "tone": tone}


def _summary(result: list[Reach] | _Failed | None) -> str:
    if isinstance(result, _Failed):
        return translate("BrowserCheck", "The check didn't finish. Moltrex's log says why.")
    if result is None:
        return translate(
            "BrowserCheck",
            "Moltrex's browser helper isn't installed with it, so no browser can reach Moltrex. "
            "Reinstalling Moltrex puts it back.",
        )
    if not result:
        return translate(
            "BrowserCheck",
            "No browser Moltrex knows has run on this account yet: Firefox, Chrome, Chromium, "
            "Brave, Edge or Vivaldi. Open one once, then check again.",
        )
    return translate(
        "BrowserCheck",
        "“Connected now” means its extension has talked to Moltrex in the last few minutes. A "
        "browser that's ready but not connected may not have the Moltrex extension yet.",
    )
