# SPDX-License-Identifier: GPL-3.0-or-later
"""Sites that want a username and password: the prompt, and "Remember for this site" (D52).

When a download's site asks (a `LoginNeeded` event, D33):

1. If the user saved a login for that site, it's used at once, with no prompt.
2. Otherwise the site joins a queue, and QML shows `current` as the sign-in dialog, one site
   at a time. A login typed once answers every download waiting on that same site.
3. If the site refuses a login, the prompt comes back, saying so, with the username filled in.
   A refused *saved* login is deleted from the keyring: it's wrong, and would only be refused
   again.

"Remember for this site" saves to the system keyring (platform/keyring.py); unticking it
deletes what was saved for the site. Keyring calls can wait for the desktop's unlock prompt,
so they run on one worker thread. Passwords pass through here and nowhere else in the UI. They
are never kept after the call that uses them, logged, or put in a property QML can read
(golden rule 4).

The card's "Sign in…" on a download Moltrex no longer has a question for (after a restart)
tries it again: the site asks again, and that brings the prompt back with the right site.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Protocol
from urllib.parse import urlsplit

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import QObject, Signal, Slot

from moltrex.core.api import CoreAPI
from moltrex.core.events import CoreEvent, LoginNeeded
from moltrex.core.job import JobState, SiteLogin
from moltrex.ui.controller import AppController, Relay
from moltrex.ui.models import JobListModel
from moltrex.ui.words import translate

log = logging.getLogger(__name__)

REALM_MAX = 60  # the server's own words: shown, but kept short


class Keyring(Protocol):
    """platform.keyring.Keyring, or a stand-in (tests)."""

    def find(self, site: str) -> SiteLogin | None: ...

    def save(self, login: SiteLogin) -> None: ...

    def forget(self, site: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Ask:
    job_id: str
    site: str
    realm: str
    rejected: bool = False
    username: str = ""  # filled in again after a refusal
    saved_failed: bool = False  # the refused login was the remembered one


class Logins(QObject):
    changed = Signal()

    def __init__(
        self,
        controller: AppController,
        model: JobListModel,
        keyring: Keyring | None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._model = model
        self._keyring = keyring
        self._relay = Relay(self)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moltrex-keyring")
        self._queue: list[Ask] = []
        self._asked: dict[str, Ask] = {}  # job id -> its site's last question (for "Sign in…")
        self._saved_used: set[str] = set()  # job ids answered with the remembered login
        self._typed: dict[str, str] = {}  # job id -> the username typed (not a secret)
        self._closed = False

    # --- events ------------------------------------------------------------------------------

    def on_event(self, _seq: int, event: CoreEvent) -> None:
        if isinstance(event, LoginNeeded):
            self._needed(event)
        elif self._queue or self._asked:
            self._prune()  # a download that moved on or went has no question any more

    def _needed(self, event: LoginNeeded) -> None:
        realm = (event.realm or "").strip()
        if len(realm) > REALM_MAX:
            realm = realm[: REALM_MAX - 1] + "…"
        ask = Ask(event.job_id, event.site, realm, event.rejected)
        self._asked[event.job_id] = ask
        if event.rejected:
            username = self._typed.get(event.job_id, "")
            if event.job_id in self._saved_used:
                self._saved_used.discard(event.job_id)
                ask = replace(ask, saved_failed=True)
                self._in_background(lambda k: k.forget(event.site), None)
            self._enqueue(replace(ask, username=username))
        elif self._keyring is not None:
            keyring = self._keyring
            self._in_background(
                lambda _k: keyring.find(event.site),
                lambda found: self._use_saved(ask, found),
            )
        else:
            self._enqueue(ask)

    def _use_saved(self, ask: Ask, found: SiteLogin | None) -> None:
        if found is None or found.site != ask.site:
            self._enqueue(ask)
            return
        log.info("Using the remembered login for %s", ask.site)
        self._saved_used.add(ask.job_id)
        self._typed[ask.job_id] = found.username
        self._controller.run(CoreAPI.log_in, ask.job_id, found.username, found.password)

    # --- the queue QML shows -----------------------------------------------------------------

    def _enqueue(self, ask: Ask) -> None:
        if self._closed:
            return
        was = self._current()
        self._queue = [a for a in self._queue if a.job_id != ask.job_id] + [ask]
        if self._current() != was:
            self.changed.emit()

    def _current(self) -> Ask | None:
        return self._queue[0] if self._queue else None

    def _prune(self) -> None:
        def waiting(job_id: str) -> bool:
            job = self._model.job(job_id)
            return job is not None and job.state is JobState.FAILED

        was = self._current()
        self._queue = [a for a in self._queue if waiting(a.job_id)]
        for job_id in [j for j in self._asked if self._model.job(j) is None]:
            self._forget_job(job_id)
        if self._current() != was:
            self.changed.emit()

    def _forget_job(self, job_id: str) -> None:
        self._asked.pop(job_id, None)
        self._typed.pop(job_id, None)
        self._saved_used.discard(job_id)

    def _prompt(self) -> dict[str, object]:
        ask = self._current()
        if ask is None:
            return {}
        return {
            "jobId": ask.job_id,
            "host": urlsplit(ask.site).netloc or ask.site,
            "realm": ask.realm,
            "rejected": ask.rejected,
            "savedFailed": ask.saved_failed,
            "username": ask.username,
            "canRemember": self._keyring is not None,
        }

    #: The question on screen now ({} = none): jobId, host, realm, rejected, savedFailed,
    #: username, canRemember. Never a password.
    current = QtProperty(dict, _prompt, notify=changed)

    # --- answers from QML --------------------------------------------------------------------

    @Slot(str, str, bool)
    def submit(self, username: str, password: str, remember: bool) -> None:
        """The dialog's "Sign in": try the download again with these, and every other download
        waiting on the same site."""
        ask = self._current()
        if ask is None:
            return
        same_site = [a for a in self._queue if a.site == ask.site]
        self._queue = [a for a in self._queue if a.site != ask.site]
        for each in same_site:
            self._typed[each.job_id] = username
            self._saved_used.discard(each.job_id)
            self._controller.run(CoreAPI.log_in, each.job_id, username, password)
        if remember:
            login = SiteLogin(ask.site, username, password)
            self._in_background(
                lambda k: k.save(login),
                None,
                failed=translate(
                    "Logins",
                    "Moltrex couldn't save the login in your keyring. "
                    "You'll be asked again next time.",
                ),
            )
        else:
            site = ask.site
            self._in_background(lambda k: k.forget(site), None)  # "don't remember" means it
        self.changed.emit()

    @Slot()
    def dismiss(self) -> None:
        """Cancel: the download keeps waiting, and its card's "Sign in…" asks again."""
        if self._queue:
            self._queue.pop(0)
            self.changed.emit()

    @Slot(str)
    def signIn(self, job_id: str) -> None:
        """The error card's "Sign in…"."""
        ask = self._asked.get(job_id)
        if ask is None:  # Moltrex restarted since the site asked: let it ask again
            self._controller.resume(job_id)
            return
        self._enqueue(replace(ask, rejected=False, saved_failed=False))

    # --- the keyring, off the GUI thread -----------------------------------------------------

    def _in_background[T](
        self,
        work: Callable[[Keyring], T],
        then: Callable[[T | None], None] | None,
        *,
        failed: str = "",
    ) -> None:
        keyring = self._keyring
        if keyring is None or self._closed:
            return
        future = self._worker.submit(work, keyring)

        def done(f: Future[T]) -> None:
            if self._closed:
                return
            exc = f.exception()
            if exc is not None:
                log.warning("keyring: %s", exc)
                if failed:
                    self._controller.notice.emit(failed)
                if then is not None:
                    then(None)  # nothing found, as far as anyone can tell
                return
            if then is not None:
                then(f.result())

        self._relay.when_done(future, done)

    def close(self) -> None:
        self._closed = True
        self._queue.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
