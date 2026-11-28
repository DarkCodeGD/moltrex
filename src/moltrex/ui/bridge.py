# SPDX-License-Identifier: GPL-3.0-or-later
"""The one road from the core to the Qt thread (D40).

Core events are emitted on the core thread; Qt objects may only be touched on the Qt thread.
The bridge is the border crossing:

* **Every event gets a number** (`seq`) on the core thread, in the order the core emitted them.
  The model uses it to never let an old progress update undo a newer snapshot.
* **State events travel at once**, in order, as a queued Qt signal: a click on Pause shows up
  in the next frame, not the next batch.
* **Progress is batched.** The core already sends at most ~5 per second per job (golden rule 2),
  but 50 running downloads would still be 250 signals a second. The bridge keeps only the latest
  update per job and hands the UI one batch every `interval_ms`: one model update, one repaint.

Like a mail room that forwards letters right away but bundles the newspapers into one daily
delivery, keeping only the latest edition of each.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from moltrex.core.events import CoreEvent, JobProgress, Subscriber

#: How often progress reaches the UI: matches the core's own ~5 per second per job.
PROGRESS_INTERVAL_MS = 200

ProgressBatch = list[tuple[int, JobProgress]]


class EventBridge(QObject):
    """Create it on the Qt thread; `subscribe` is `CoreAPI.subscribe` (thread-safe)."""

    #: (seq, event): any event except JobProgress, in the core's order
    arrived = Signal(object, object)
    #: [(seq, JobProgress), ...]: the latest update per job since the last batch
    progress = Signal(object)
    _incoming = Signal(object, object)

    def __init__(
        self,
        subscribe: Callable[[Subscriber], Callable[[], None]],
        *,
        interval_ms: int = PROGRESS_INTERVAL_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[int, JobProgress]] = {}
        self._seq = 0  # written only on the core thread
        self._incoming.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.flush)
        self._timer.start()
        self._unsubscribe: Callable[[], None] | None = subscribe(self._on_core_event)

    @property
    def last_seq(self) -> int:
        """The number of the last event seen. Read it on the core thread (in a `CoreRunner.call`)
        to tie a snapshot like `list_jobs` to the event stream."""
        return self._seq

    def _on_core_event(self, event: CoreEvent) -> None:  # the core thread
        self._seq += 1
        seq = self._seq
        if isinstance(event, JobProgress):
            with self._lock:
                self._pending[event.job_id] = (seq, event)
        else:
            self._incoming.emit(seq, event)  # queued: delivered on the Qt thread

    @Slot(object, object)
    def _deliver(self, seq: int, event: CoreEvent) -> None:
        self.arrived.emit(seq, event)

    @Slot()
    def flush(self) -> None:
        """Hand the UI the progress gathered since the last batch (if any)."""
        with self._lock:
            if not self._pending:
                return
            batch = list(self._pending.values())
            self._pending.clear()
        self.progress.emit(batch)

    def close(self) -> None:
        """Stop listening. Call on the Qt thread before the bridge goes away."""
        self._timer.stop()
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
