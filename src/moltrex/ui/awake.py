# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the computer awake while downloads run, unless the user said not to (D50).

Wanted = at least one download running and `app.keep_awake` on. When that turns true the
inhibitor is held at once. When it turns false it lingers for `LINGER_MS` before letting go,
so the gap between one queued download and the next doesn't flicker the desktop's "blocking
sleep" note on and off. Switching the setting off lets go at once: that's an explicit "no".

The inhibitor's D-Bus calls run on one worker thread (in order), never on the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from PySide6.QtCore import QObject, QTimer

from moltrex.ui.words import translate

LINGER_MS = 15_000


def reason() -> str:
    """What the desktop's battery applet shows as the reason it stays awake."""
    return translate("KeepAwake", "Downloading files")


class Inhibitor(Protocol):
    def hold(self, reason: str) -> bool: ...

    def release(self) -> None: ...


class KeepAwake(QObject):
    """Call `update()` whenever the running count or the settings may have changed."""

    def __init__(
        self,
        running: Callable[[], int],
        allowed: Callable[[], bool],
        inhibitor: Inhibitor,
        *,
        linger_ms: int = LINGER_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._running = running
        self._allowed = allowed
        self._inhibitor = inhibitor
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moltrex-awake")
        self._holding = False  # what we last asked the worker for
        self._closed = False
        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.setInterval(linger_ms)
        self._linger.timeout.connect(self._let_go)
        self.update()

    @property
    def holding(self) -> bool:
        return self._holding

    def update(self) -> None:
        """Re-check what's wanted. Cheap: called on every count change."""
        if self._closed:
            return
        allowed = self._allowed()
        if allowed and self._running() > 0:
            self._linger.stop()
            if not self._holding:
                self._holding = True
                self._worker.submit(self._inhibitor.hold, reason())
        elif self._holding:
            if not allowed:
                self._let_go()  # switched off: now, not in 15 s
            elif not self._linger.isActive():
                self._linger.start()

    def _let_go(self) -> None:
        self._linger.stop()
        if self._holding:
            self._holding = False
            self._worker.submit(self._inhibitor.release)

    def close(self) -> None:
        """Let go and wait for it (quitting): the desktop shouldn't keep a stale note even for
        the moment it takes the bus to notice we're gone."""
        if self._closed:
            return
        self._let_go()
        self._closed = True
        self._worker.shutdown(wait=True)
