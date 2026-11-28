# SPDX-License-Identifier: GPL-3.0-or-later
"""`AppController`: everything QML can ask for, in one object (D40).

QML calls its slots ("pause this", "add these links"); it turns each into a `CoreAPI` command
sent through `CoreRunner.call` (golden rule 2). The answer comes back on the core thread, so
`Relay` carries it to the Qt thread before anything touches Qt. A command the core refuses comes
back as `notice`: the core's own plain sentence (golden rule 6), shown as a toast.

It also keeps the window's totals (speed, counts) and the speed graph's history: a fixed-size
ring of one sample per second, so a week-long session uses exactly as much memory as a minute.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any, Concatenate, Protocol

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from moltrex.core.api import CoreAPI
from moltrex.core.errors import CoreError
from moltrex.core.events import CoreEvent, LoginNeeded
from moltrex.ui import format as fmt
from moltrex.ui.models import JobListModel, StateKey

log = logging.getLogger(__name__)

HISTORY_SECONDS = 120  # the graph's "2 min" view
SAMPLE_MS = 1000


class Commands(Protocol):
    """`CoreRunner.call`: run a CoreAPI method on the core thread, get a Future back."""

    def __call__[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Future[T]: ...


class Relay(QObject):
    """Runs a callback on the Qt thread when a Future (completed on any thread) is done."""

    _done = Signal(object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._done.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def when_done[T](self, future: Future[T], callback: Callable[[Future[T]], None]) -> None:
        future.add_done_callback(lambda f: self._done.emit(callback, f))

    @Slot(object, object)
    def _run(self, callback: Callable[[Future[Any]], None], future: Future[Any]) -> None:
        callback(future)


class AppController(QObject):
    notice = Signal(str)  # a sentence for a toast
    showRequested = Signal()  # a second launch asked for the window (D35)
    loginNeeded = Signal(str, str, str, bool)  # job id, site, realm, rejected (D33)
    totalsChanged = Signal()
    historyChanged = Signal()
    _show = Signal()

    def __init__(
        self, model: JobListModel, commands: Commands, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._model = model
        self._commands = commands
        self._relay = Relay(self)
        self._history: deque[float] = deque([0.0] * HISTORY_SECONDS, maxlen=HISTORY_SECONDS)
        model.statesChanged.connect(self.totalsChanged)
        model.progressed.connect(self.totalsChanged)
        model.modelReset.connect(self.totalsChanged)
        self._show.connect(self.showRequested, Qt.ConnectionType.QueuedConnection)
        self._sampler = QTimer(self)
        self._sampler.setInterval(SAMPLE_MS)
        self._sampler.timeout.connect(self.sample)
        self._sampler.start()

    # --- commands ----------------------------------------------------------------------------

    def run[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> None:
        """Send a command; a refusal becomes a `notice`, anything else is logged."""
        try:
            future = self._commands(method, *args, **kwargs)
        except RuntimeError as exc:  # the core has stopped (the app is closing)
            log.warning("command %s not sent: %s", method.__name__, exc)
            return
        self._relay.when_done(future, self._report)

    def run_then[T](
        self,
        method: Callable[[CoreAPI], Coroutine[Any, Any, T]],
        on_result: Callable[[Future[T]], None],
    ) -> None:
        """Send a command and hand its successful result to `on_result` on the Qt thread."""
        try:
            future = self._commands(method)
        except RuntimeError as exc:
            log.warning("command %s not sent: %s", method.__name__, exc)
            return

        def done(f: Future[T]) -> None:
            if f.exception() is None:
                on_result(f)
            else:
                self._report(f)

        self._relay.when_done(future, done)

    def _report(self, future: Future[Any]) -> None:
        exc = future.exception()
        if exc is None:
            return
        if isinstance(exc, CoreError):
            self.notice.emit(str(exc))
        else:
            log.error("a command failed", exc_info=exc)
            self.notice.emit("Moltrex couldn't do that. The log has the details.")

    @Slot(str)
    def pause(self, job_id: str) -> None:
        self.run(CoreAPI.pause, job_id)

    @Slot(str)
    def resume(self, job_id: str) -> None:
        self.run(CoreAPI.resume, job_id)

    @Slot(str)
    def cancel(self, job_id: str) -> None:
        self.run(CoreAPI.cancel, job_id)

    @Slot(str)
    def remove(self, job_id: str) -> None:
        self.run(CoreAPI.remove, job_id)

    @Slot(str)
    def restart(self, job_id: str) -> None:
        self.run(CoreAPI.restart, job_id)

    @Slot()
    def pauseAll(self) -> None:
        self.run(CoreAPI.pause_all)

    @Slot()
    def resumeAll(self) -> None:
        self.run(CoreAPI.resume_all)

    @Slot(str, int)
    def setSpeedLimit(self, job_id: str, kib_per_s: int) -> None:
        self.run(CoreAPI.set_speed_limit, job_id, kib_per_s)

    @Slot(str, result=int)
    def addLinks(self, text: str) -> int:
        """Queue every link in `text` (one per line or separated by spaces). Returns how many
        were sent; the core says which it can't download."""
        links = [part for part in text.split() if part]
        for link in links:
            self.run(CoreAPI.add, link)
        return len(links)

    # --- events the window cares about -------------------------------------------------------

    @Slot(object, object)
    def on_event(self, _seq: int, event: CoreEvent) -> None:
        if isinstance(event, LoginNeeded):
            self.loginNeeded.emit(event.job_id, event.site, event.realm or "", event.rejected)

    def request_show(self) -> None:
        """Bring the window forward. Safe from any thread (the local socket's, D35)."""
        self._show.emit()

    # --- totals and the speed graph ----------------------------------------------------------

    @Slot()
    def sample(self) -> None:
        self._history.append(self._model.total_speed())
        self.historyChanged.emit()

    def _total_speed_text(self) -> str:
        return fmt.speed(self._model.total_speed()) or "0 B/s"

    def _peak_text(self) -> str:
        return fmt.speed(max(self._history)) or "0 B/s"

    def _history_list(self) -> list[float]:
        return list(self._history)

    def _active(self) -> int:
        return self._model.count(StateKey.ACTIVE)

    def _queued(self) -> int:
        return self._model.count(StateKey.QUEUED)

    def _paused(self) -> int:
        return self._model.count(StateKey.PAUSED)

    def _done(self) -> int:
        return self._model.count(StateKey.DONE)

    def _failed(self) -> int:
        return self._model.count(StateKey.FAILED)

    def _all(self) -> int:
        return self._model.rowCount()

    totalSpeedText = QtProperty(str, _total_speed_text, notify=totalsChanged)
    peakText = QtProperty(str, _peak_text, notify=historyChanged)
    speedHistory = QtProperty(list, _history_list, notify=historyChanged)
    activeCount = QtProperty(int, _active, notify=totalsChanged)
    queuedCount = QtProperty(int, _queued, notify=totalsChanged)
    pausedCount = QtProperty(int, _paused, notify=totalsChanged)
    doneCount = QtProperty(int, _done, notify=totalsChanged)
    failedCount = QtProperty(int, _failed, notify=totalsChanged)
    allCount = QtProperty(int, _all, notify=totalsChanged)

    def stop(self) -> None:
        self._sampler.stop()
