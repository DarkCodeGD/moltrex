# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's side of every browser session (D58, D59): the `ipc.server.Browser` the local
socket hands browser messages to.

    connection threads ──► welcome / receive / close  (never wait on the core for long)
                                   │
                                   ▼
          one "moltrex-browser" worker thread: set_rules, get_status, pushes
                                   │  core calls through CoreRunner (golden rule 2's spirit:
                                   ▼  only CoreAPI)
                         the core thread ──► SettingsChanged, JobProgress ... events

Everything that waits on the core, or writes to more than one session, runs on that single
worker. So a slow core never stalls a socket's reader, a stuck browser never stalls the core
(and a session's writes time out, `ipc.server.Session`), and the work happens in the order it
arrived. That order is what keeps the rules' revision honest. A `set_rules` updates the
remembered rules before the `SettingsChanged` it caused is handled, which then finds nothing
new. So the browser that made the change gets one reply, and every other browser gets one
pushed `rules` event.

The rules' `rev` counts changes since Moltrex started. It only needs to differ when the rules
do: every `welcome` carries the rules, and a restart of Moltrex ends every session.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from moltrex.browser.rules import RulesRefused, changed, to_settings, to_wire
from moltrex.core.api import CoreAPI
from moltrex.core.events import CoreEvent, JobChanged, JobProgress, JobRemoved, SettingsChanged
from moltrex.core.filenames import display_name
from moltrex.core.job import ACTIVE_STATES, Job, JobState
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import BrowserSettings, InvalidSettingError
from moltrex.ipc import protocol
from moltrex.ipc.server import Session

log = logging.getLogger(__name__)

#: What this Moltrex can take from the extension (welcome's `features`). `catch` and `add` join
#: as Phase 3 lands them; an extension uses only what's listed here.
FEATURES = ("rules", "status")

MAX_STATUS_DOWNLOADS = 20  # PROTOCOL.md: the running ones, then the waiting ones
CORE_TIMEOUT = 10.0  # a core call that takes longer is a bug: answer `failed`, don't hang

_STATES = {
    JobState.QUEUED: "waiting",
    JobState.RUNNING: "downloading",
    JobState.VERIFYING: "verifying",  # PROTOCOL.md: an extension shows a state it doesn't know
    JobState.PAUSED: "paused",
    JobState.FAILED: "failed",
    JobState.DONE: "done",
}


class BrowserSide:
    """Serves browser sessions for one running core. `close()` when the app stops."""

    def __init__(self, core: CoreRunner, *, core_timeout: float = CORE_TIMEOUT) -> None:
        self._core = core
        self._timeout = core_timeout
        self._lock = threading.Lock()
        self._sessions: set[Session] = set()
        self._speeds: dict[str, float] = {}  # job id -> bytes per second, while it runs
        self._work = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moltrex-browser")
        settings = self._call(CoreAPI.get_settings)
        self._browser: BrowserSettings = settings.browser
        self._rev = 1
        self._unsubscribe = core.api.subscribe(self._on_core_event)

    # --- ipc.server.Browser -------------------------------------------------------------------

    def welcome(self, session: Session) -> Mapping[str, object]:
        with self._lock:
            self._sessions.add(session)
            rules = to_wire(self._browser, self._rev)
        hello = session.hello
        log.info("The %s extension %s connected", hello.browser, hello.client_version or "?")
        return {"features": list(FEATURES), "rules": rules}

    def receive(self, session: Session, request: protocol.Request) -> None:
        match request:
            case protocol.GetRules(id=re):
                with self._lock:
                    rules = to_wire(self._browser, self._rev)
                session.reply(re, "rules", rules=rules)
            case protocol.SetRules(id=re, changes=changes):
                self._answer(session, re, lambda: self._set_rules(session, re, changes))
            case protocol.GetStatus(id=re):
                self._answer(session, re, lambda: self._status(session, re))
            case protocol.Catch(id=re) | protocol.Add(id=re):
                message = f"This Moltrex doesn't take {_kind(request)} yet."
                session.send(protocol.error(message, code="unsupported", re=re))
            case _:  # withdraw, page_opened: answers to things this Moltrex never asks yet
                log.debug("Ignored a %s from the browser", _kind(request))

    def close(self, session: Session) -> None:
        with self._lock:
            self._sessions.discard(session)

    # --- the worker -----------------------------------------------------------------------------

    def _set_rules(self, session: Session, re: int, changes: Mapping[str, object]) -> None:
        try:
            stored = to_settings(changes)
            settings = self._call(CoreAPI.update_settings, {"browser": stored})
        except RulesRefused as exc:
            session.send(protocol.error(str(exc), code="invalid", re=re, field=exc.field))
            return
        except InvalidSettingError as exc:  # to_settings checked each value: shouldn't happen
            session.send(protocol.error(str(exc), code="invalid", re=re))
            return
        rules, others = self._remember(settings.browser)
        session.reply(re, "rules", rules=rules)
        self._push(rules, [s for s in others if s is not session])

    def _status(self, session: Session, re: int) -> None:
        jobs = self._call(CoreAPI.list_jobs)
        with self._lock:
            speeds = dict(self._speeds)
        running = [j for j in jobs if j.state in ACTIVE_STATES]
        waiting = [j for j in jobs if j.state is JobState.QUEUED]
        shown = (running + waiting)[:MAX_STATUS_DOWNLOADS]
        session.reply(
            re,
            "status",
            speed=round(sum(speeds.get(j.id, 0.0) for j in running)),
            downloads=[_download(job, speeds.get(job.id, 0.0)) for job in shown],
        )

    def _settings_changed(self, browser: BrowserSettings) -> None:
        rules, sessions = self._remember(browser)
        self._push(rules, sessions)

    def _remember(self, browser: BrowserSettings) -> tuple[dict[str, object], list[Session]]:
        """Keep `browser` as the current rules. Returns them, and the sessions that need to
        hear about them (none when nothing changed)."""
        with self._lock:
            if not changed(self._browser, browser):
                return to_wire(self._browser, self._rev), []
            self._browser = browser
            self._rev += 1
            return to_wire(browser, self._rev), list(self._sessions)

    def _push(self, rules: Mapping[str, object], sessions: list[Session]) -> None:
        for session in sessions:
            session.send(protocol.reply("rules", rules=rules))

    # --- plumbing --------------------------------------------------------------------------------

    def _on_core_event(self, event: CoreEvent) -> None:
        """On the core thread: note it, and leave anything slow to the worker."""
        match event:
            case SettingsChanged(settings=settings):
                self._later(lambda: self._settings_changed(settings.browser))
            case JobProgress(job_id=job_id, speed_bps=speed):
                with self._lock:
                    self._speeds[job_id] = speed
            case JobChanged(job=job) if job.state not in ACTIVE_STATES:
                with self._lock:
                    self._speeds.pop(job.id, None)
            case JobRemoved(job_id=job_id):
                with self._lock:
                    self._speeds.pop(job_id, None)
            case _:
                pass

    def _answer(self, session: Session, re: int, work: Callable[[], None]) -> None:
        """Run a request's work on the worker. A bug still answers: `failed`, never silence."""

        def run() -> None:
            try:
                work()
            except Exception:
                log.exception("Answering a browser request failed")
                message = "Something went wrong in Moltrex; its log has the details."
                session.send(protocol.error(message, code="failed", re=re))

        self._later(run)

    def _later(self, work: Callable[[], None]) -> None:
        def run() -> None:
            try:
                work()
            except Exception:
                log.exception("Browser work failed")

        with contextlib.suppress(RuntimeError):  # stopped: Moltrex is quitting, sessions too
            self._work.submit(run)

    def _call[T](self, method: Callable[..., Coroutine[Any, Any, T]], *args: object) -> T:
        return self._core.call(method, *args).result(self._timeout)

    def stop(self) -> None:
        """No more events, no more work. The sessions themselves end with the server."""
        self._unsubscribe()
        self._work.shutdown(wait=True, cancel_futures=True)


def _download(job: Job, speed: float) -> dict[str, object]:
    running = job.state in ACTIVE_STATES
    left = None if job.size_total is None else max(job.size_total - job.size_done, 0)
    return {
        "id": job.id,
        "name": display_name(job.filename, job.url),
        "state": _STATES.get(job.state, str(job.state)),
        "done": job.size_done,
        "total": job.size_total,
        "speed": round(speed) if running else 0,
        "eta": round(left / speed) if running and left is not None and speed >= 1 else None,
    }


def _kind(request: object) -> str:
    """A parsed request's wire name: `GetStatus` -> `get_status`."""
    name = type(request).__name__
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in name).lstrip("_")
