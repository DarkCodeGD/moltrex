# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's side of every browser session (D58, D59): the `ipc.server.Browser` the local
socket hands browser messages to.

    connection threads ──► welcome / receive / close  (never wait on the core for long)
                                   │
                                   ▼
   one "moltrex-browser" worker thread: catch, set_rules, get_status, pushes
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

A `catch` (D57) is judged again with the current rules (`catching.judge`), then left to the
browser, taken, or asked about through the `Asker` the window lends (`question.AskRelay`). The
answer comes back on the Qt thread and goes to the worker too. A catch waiting for its answer
is in `_catches` until one of three things ends it, whichever comes first: the answer, the
browser's `withdraw`, or its session closing. Only the first one to take it from there acts.

**A new link for an expired one (D73).** `new_link` puts a download in `_awaiting` and asks an
extension to open its page (`open_page`). The next catch or `add` that `refresh.matches` it
continues that download instead of starting another: no rule and no question, because the user
asked for exactly this. A download leaves `_awaiting` as soon as it's anything but failed.

The rules' `rev` counts changes since Moltrex started. It only needs to differ when the rules
do: every `welcome` carries the rules, and a restart of Moltrex ends every session.
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import threading
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import Future, InvalidStateError, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from moltrex.browser.catching import address, cookies_for, judge, remembered, request_for
from moltrex.browser.pages import page_of
from moltrex.browser.question import Answer, Asker, AskRelay, Family, Question
from moltrex.browser.refresh import matches
from moltrex.browser.rules import RulesRefused, changed, to_settings, to_wire
from moltrex.core.api import CoreAPI
from moltrex.core.errors import CoreError, UnsupportedUrlError
from moltrex.core.events import CoreEvent, JobChanged, JobProgress, JobRemoved, SettingsChanged
from moltrex.core.filenames import display_name, sanitise
from moltrex.core.job import ACTIVE_STATES, Job, JobState
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import BrowserSettings, InvalidSettingError
from moltrex.ipc import protocol
from moltrex.ipc.server import Session

log = logging.getLogger(__name__)

#: What this Moltrex can take from the extension (welcome's `features`); an extension uses only
#: what's listed here.
FEATURES = ("catch", "add", "rules", "status")

#: Why a private window's link was left to the browser (`add`'s `failed`).
PRIVATE_LEFT = (
    "Moltrex leaves downloads from private windows to the browser. "
    "Settings → Browser can change that."
)

MAX_STATUS_DOWNLOADS = 20  # PROTOCOL.md: the running ones, then the waiting ones
OPEN_TIMEOUT = 3.0  # an extension that hasn't opened a page by now won't: open it ourselves
CORE_TIMEOUT = 10.0  # a core call that takes longer is a bug: answer `failed`, don't hang

_STATES = {
    JobState.QUEUED: "waiting",
    JobState.RUNNING: "downloading",
    JobState.VERIFYING: "verifying",  # PROTOCOL.md: an extension shows a state it doesn't know
    JobState.PAUSED: "paused",
    JobState.FAILED: "failed",
    JobState.DONE: "done",
}


@dataclass(frozen=True, slots=True)
class _Catch:
    """A catch waiting for the user's answer."""

    session: Session
    re: int
    download: protocol.Download
    site: str


class BrowserSide:
    """Serves browser sessions for one running core. `close()` when the app stops."""

    def __init__(
        self, core: CoreRunner, *, asker: Asker | None = None, core_timeout: float = CORE_TIMEOUT
    ) -> None:
        self._core = core
        self._timeout = core_timeout
        self._asker: Asker = asker if asker is not None else AskRelay()  # unset: never asks
        self._lock = threading.Lock()
        self._sessions: set[Session] = set()
        self._numbers: dict[Session, int] = {}  # each session's number, for question keys
        self._counter = itertools.count(1)
        self._catches: dict[str, _Catch] = {}  # question key -> the catch waiting for it
        self._awaiting: dict[str, None] = {}  # failed jobs waiting for a new link, oldest first
        self._opening: dict[tuple[Session, int], Future[bool]] = {}  # open_page, unanswered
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
            self._numbers[session] = next(self._counter)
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
            case protocol.Catch(id=re, download=download):
                self._later(lambda: self._catch(session, re, download))
            case protocol.Withdraw(catch=re):
                self._later(lambda: self._withdraw(session, re))
            case protocol.Add(id=re, downloads=downloads):
                self._answer(session, re, lambda: self._add(session, re, downloads))
            case protocol.PageOpened(re=re, ok=ok):
                self._later(lambda: self._opened(session, re, ok=ok))
            case protocol.Failed(re=re, code=code):
                log.info("The extension couldn't do what Moltrex asked (%s)", code)
                self._later(lambda: self._opened(session, re, ok=False))
            case _:
                log.debug("Ignored a %s from the browser", _kind(request))

    def open_families(self) -> set[str]:
        """The browser families with an extension talking to Moltrex now ("firefox",
        "chromium"), for Settings → Browser's connection check (D68). From any thread."""
        with self._lock:
            return {session.hello.browser for session in self._sessions}

    def close(self, session: Session) -> None:
        """The session ended: its questions go (the extension resumes the browser's copies)."""
        with self._lock:
            self._sessions.discard(session)
            self._numbers.pop(session, None)
            gone = [key for key, c in self._catches.items() if c.session is session]
            for key in gone:
                del self._catches[key]
            unopened = [self._opening.pop(k) for k in list(self._opening) if k[0] is session]
        for key in gone:
            self._asker.withdraw(key)
        for asked in unopened:
            _resolve(asked, ok=False)

    # --- a new link for an expired one (D73) -----------------------------------------------------

    def new_link(self, job: Job) -> Future[bool]:
        """The user wants a new link for `job` (failed: its link expired). From now on a link
        they click that matches it continues it. Opens its page in the browser it came from, if
        that one's extension is here; resolves to whether it did, so the caller can open the page
        another way. From any thread."""
        asked: Future[bool] = Future()
        with self._lock:
            self._awaiting.pop(job.id, None)
            self._awaiting[job.id] = None  # the newest last: it's matched first
            session = None if job.request.private else self._opener(job)
        if session is None:
            asked.set_result(False)
            return asked

        def send() -> None:  # on the worker, as its answer is handled: so never before this
            re = session.request("open_page", url=page_of(job), job=job.id)
            if re is None:
                _resolve(asked, ok=False)
                return
            with self._lock:
                self._opening[(session, re)] = asked
            timer = threading.Timer(
                OPEN_TIMEOUT, lambda: self._later(lambda: self._opened(session, re, ok=False))
            )
            timer.daemon = True
            timer.start()
            asked.add_done_callback(lambda _f: timer.cancel())

        self._later(send)
        return asked

    def _opener(self, job: Job) -> Session | None:
        """The session to open `job`'s page through: the browser it came from (that one is
        signed in), else the one that connected last. Under the lock."""
        came_from = "firefox" if "Firefox/" in (job.request.user_agent or "") else "chromium"
        able = [s for s in self._sessions if "open_page" in s.hello.features and not s.closed]
        return max(
            able,
            key=lambda s: (s.hello.browser == came_from, self._numbers.get(s, 0)),
            default=None,
        )

    def _opened(self, session: Session, re: int, *, ok: bool) -> None:
        with self._lock:
            asked = self._opening.pop((session, re), None)
        if asked is not None:
            _resolve(asked, ok=ok)

    def _continue(self, download: protocol.Download) -> str | None:
        """The id of the download this link continues, now running again; None when no download
        is waiting for it. On the worker."""
        with self._lock:
            awaiting = list(reversed(self._awaiting))
            private_ok = self._browser.private_windows
        if download.private and not private_ok:
            return None  # those are never looked at, whatever is waiting
        for job_id in awaiting:
            try:
                if not matches(self._call(CoreAPI.get, job_id), download):
                    continue
                self._call(
                    CoreAPI.new_link,
                    job_id,
                    address(download),
                    request=request_for(download),
                    cookies=cookies_for(download),
                    filename=download.filename or None,
                )
            except CoreError as exc:  # removed or started again meanwhile: an ordinary link then
                log.info("Job %s no longer takes a new link: %s", job_id, exc)
                continue
            return job_id
        return None

    # --- catching (D57) ---------------------------------------------------------------------------

    def _catch(self, session: Session, re: int, download: protocol.Download) -> None:
        """On the worker: judge, then leave, take or ask. Always ends in exactly one `caught`."""
        key = self._key(session, re)
        try:
            with self._lock:
                rules = self._browser
            if (job_id := self._continue(download)) is not None:
                self._caught(session, re, "moltrex", job=job_id)
                return
            verdict = judge(rules, download)
            size = "unknown size" if download.size is None else f"{download.size} bytes"
            log.info(
                "The %s extension caught a download (%s): %s",
                session.hello.browser,
                size,
                verdict.action,
            )
            if verdict.action == "leave":
                self._caught(session, re, "browser", reason="rule")
            elif not self._call(CoreAPI.handles, address(download)):
                self._caught(session, re, "browser", reason="unsupported")
            elif verdict.action == "take":
                self._take(session, re, download, Answer(moltrex=True))
            else:
                with self._lock:
                    self._catches[key] = _Catch(session, re, download, verdict.site)
                question = Question(
                    key=key,
                    url=address(download),
                    filename=sanitise(download.filename or "", ""),
                    size=download.size,
                    site=verdict.site,
                    browser=_family(session.hello.browser),
                )
                self._asker.ask(
                    question, lambda answer: self._later(lambda: self._answered(key, answer))
                )
        except Exception:
            log.exception("Catching a browser download failed")
            with self._lock:
                self._catches.pop(key, None)
            self._caught(session, re, "browser", reason="failed")

    def _answered(self, key: str, answer: Answer) -> None:
        with self._lock:
            waiting = self._catches.pop(key, None)
        if waiting is None:
            return  # withdrawn, or its session closed: the browser has it already
        session, re = waiting.session, waiting.re
        try:
            if answer.remember and waiting.site:
                self._remember_site(waiting.site, moltrex=answer.moltrex)
            if answer.moltrex:
                self._take(session, re, waiting.download, answer)
            else:
                self._caught(session, re, "browser", reason="user")
        except Exception:
            log.exception("Acting on the answer to a browser download failed")
            self._caught(session, re, "browser", reason="failed")

    def _withdraw(self, session: Session, re: int) -> None:
        key = self._key(session, re)
        with self._lock:
            waiting = self._catches.pop(key, None)
        if waiting is None:
            return  # already answered: PROTOCOL.md says to ignore it
        self._asker.withdraw(key)
        self._caught(session, re, "browser", reason="withdrawn")

    def _take(self, session: Session, re: int, download: protocol.Download, answer: Answer) -> None:
        try:
            job = self._call(
                CoreAPI.add,
                address(download),
                filename=download.filename or None,
                target_dir=answer.folder or None,
                category=answer.category or None,
                request=request_for(download),
                cookies=cookies_for(download),
            )
        except UnsupportedUrlError:
            self._caught(session, re, "browser", reason="unsupported")
            return
        except CoreError as exc:
            log.warning("Moltrex couldn't take a browser download: %s", exc)
            self._caught(session, re, "browser", reason="failed")
            return
        self._caught(session, re, "moltrex", job=job.id)

    # --- adding links on purpose (the right-click menu, D69) -------------------------------------

    def _add(self, session: Session, re: int, downloads: tuple[protocol.Download, ...]) -> None:
        """On the worker: the user sent these links themselves, so no rule and no question
        stands in the way, but a private window's stay in the browser while Moltrex is set to
        leave those alone. The extension checks that too; the app is the one that decides."""
        with self._lock:
            private_ok = self._browser.private_windows
        added: list[str] = []
        failed: list[dict[str, str]] = []
        for download in downloads:
            url = address(download)
            if download.private and not private_ok:
                failed.append({"url": url, "message": PRIVATE_LEFT})
                continue
            if (job_id := self._continue(download)) is not None:
                added.append(job_id)
                continue
            try:
                job = self._call(
                    CoreAPI.add,
                    url,
                    filename=download.filename or None,
                    request=request_for(download),
                    cookies=cookies_for(download),
                )
            except CoreError as exc:  # already in plain words, as for a second launch's links
                failed.append({"url": url, "message": str(exc)})
            else:
                added.append(job.id)
        session.reply(re, "added", added=added, failed=failed)

    def _remember_site(self, site: str, *, moltrex: bool) -> None:
        """The answer's "Do the same for <site> from now on": a site rule, sent to every browser."""
        with self._lock:
            rules = self._browser
        try:
            settings = self._call(
                CoreAPI.update_settings, {"browser": remembered(rules, site, moltrex=moltrex)}
            )
        except (InvalidSettingError, CoreError) as exc:  # no name a rule can hold, or a full list
            log.warning("Couldn't make a rule for a site: %s", exc)
            return  # the answer itself still counts
        self._push(*self._remember(settings.browser))

    def _caught(self, session: Session, re: int, decision: str, **fields: object) -> None:
        with self._lock:
            rev = self._rev
        session.reply(re, "caught", decision=decision, rules_rev=rev, **fields)

    def _key(self, session: Session, re: int) -> str:
        with self._lock:
            number = self._numbers.get(session, 0)
        return f"{number}:{re}"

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
            case JobChanged(job=job):
                with self._lock:
                    if job.state not in ACTIVE_STATES:
                        self._speeds.pop(job.id, None)
                    if job.state is not JobState.FAILED:  # it goes on: nothing to wait for
                        self._awaiting.pop(job.id, None)
            case JobRemoved(job_id=job_id):
                with self._lock:
                    self._speeds.pop(job_id, None)
                    self._awaiting.pop(job_id, None)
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

    def _call[T](
        self, method: Callable[..., Coroutine[Any, Any, T]], *args: object, **kwargs: object
    ) -> T:
        return self._core.call(method, *args, **kwargs).result(self._timeout)

    def stop(self) -> None:
        """No more events, no more work. The sessions themselves end with the server."""
        self._unsubscribe()
        self._work.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            unopened, self._opening = list(self._opening.values()), {}
        for asked in unopened:
            _resolve(asked, ok=False)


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


def _resolve(asked: Future[bool], *, ok: bool) -> None:
    with contextlib.suppress(InvalidStateError):  # answered already (a late reply, the timer)
        asked.set_result(ok)


def _family(browser: str) -> Family:
    return browser if browser in ("firefox", "chromium") else "other"  # pyright: ignore[reportReturnType]


def _kind(request: object) -> str:
    """A parsed request's wire name: `GetStatus` -> `get_status`."""
    name = type(request).__name__
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in name).lstrip("_")
