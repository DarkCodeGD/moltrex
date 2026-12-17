# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser's question, "Download with Moltrex?", in the window's session (D57): the
`browser.question.Asker` the browser side asks through.

    any thread ── ask(question, answered) ──► queued on the Qt thread
    QML shows `current`, one question at a time, in their own small window
    the user answers ──► answered(Answer) is called on the Qt thread ──► the next one shows

A catch the browser withdraws (the user cancelled it there) leaves the queue without an answer:
the browser side answers it itself. When the window's session ends, every question still waiting
gets "let the browser have it", so no browser download is left paused.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import QObject, Qt, Signal, Slot

from moltrex.browser.question import Answer, Question
from moltrex.core.organise import CATEGORIES, DEFAULT_RULES, OrganiseRules
from moltrex.core.settings import site_problem
from moltrex.ui import format as fmt
from moltrex.ui.controller import local_path
from moltrex.ui.words import translate

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Asked:
    question: Question
    answered: Callable[[Answer], None]


class Questions(QObject):
    changed = Signal()
    _incoming = Signal(object)  # an _Asked, from any thread
    _withdrawn = Signal(str)  # a key, from any thread

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._queue: list[_Asked] = []
        self._rules: OrganiseRules = DEFAULT_RULES
        self._closed = False
        queued = Qt.ConnectionType.QueuedConnection  # always via the Qt thread's event loop
        self._incoming.connect(self._enqueue, queued)
        self._withdrawn.connect(self._withdraw, queued)

    # --- browser.question.Asker (any thread) -------------------------------------------------

    def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
        self._incoming.emit(_Asked(question, answered))

    def withdraw(self, key: str) -> None:
        self._withdrawn.emit(key)

    # --- on the Qt thread --------------------------------------------------------------------

    def use_rules(self, rules: OrganiseRules) -> None:
        """Which category a file falls in (the settings' `[organise]`), for its kind."""
        self._rules = rules
        if self._queue:
            self.changed.emit()

    @Slot(object)
    def _enqueue(self, asked: _Asked) -> None:
        if self._closed:
            asked.answered(Answer(moltrex=False))
            return
        self._queue.append(asked)
        self.changed.emit()  # a new first question, or one more waiting behind it

    @Slot(str)
    def _withdraw(self, key: str) -> None:
        kept = [a for a in self._queue if a.question.key != key]
        if len(kept) != len(self._queue):
            self._queue = kept
            self.changed.emit()

    def _current(self) -> dict[str, object]:
        if not self._queue:
            return {}
        q = self._queue[0].question
        name = fmt.display_name(q.filename, q.url)
        category = self._rules.category_for(name)
        size = fmt.size(q.size) or translate("Questions", "Size unknown")
        browser = (
            translate("Questions", "Firefox")
            if q.browser == "firefox"
            else translate("Questions", "Your browser")
        )
        return {
            "key": q.key,
            "name": name,
            "badge": fmt.type_badge(name),
            "detail": f"{size} · {fmt.kind(category)}",
            "intro": translate("Questions", "{browser} started a download from {site}.").format(
                browser=browser, site=q.site
            )
            if q.site
            else translate("Questions", "{browser} started a download.").format(browser=browser),
            "site": q.site,
            # A home server like "my_nas" or "[::1]" has no name a rule can hold: no tick box
            "ruleSite": "" if site_problem(q.site) else q.site,
            "size": -1 if q.size is None else q.size,
            "waiting": len(self._queue) - 1,
        }

    #: The question on screen ({} = none): key, name, badge, detail ("2.40 GB · Disk image"),
    #: intro, site, ruleSite ("" = no rule can be made for it), size (-1 = unknown), waiting (how
    #: many more after this one).
    current = QtProperty(dict, _current, notify=changed)

    @Slot(str, str, bool)
    def download(self, place: str, folder_url: str, remember: bool) -> None:
        """The "Download with Moltrex" button, to a "Save to" choice: "" (sorted by type), a
        category key, or "folder" with the folder the user picked."""
        folder = str(local_path(folder_url)) if place == "folder" and folder_url else ""
        category = place if place in CATEGORIES else ""
        self._answer(Answer(moltrex=True, category=category, folder=folder, remember=remember))

    @Slot(bool)
    def letBrowser(self, remember: bool) -> None:
        """The "Let the browser download it" button, which may make it a rule for the site."""
        self._answer(Answer(moltrex=False, remember=remember))

    @Slot()
    def dismiss(self) -> None:
        """Esc or the window's close button: the browser has it, and nothing is remembered,
        whatever the tick box says. Closing feels like backing out, so it must not hand a site
        to the browser for good (D64); only the two buttons make a rule."""
        self._answer(Answer(moltrex=False))

    def _answer(self, answer: Answer) -> None:
        if not self._queue:
            return
        asked = self._queue.pop(0)
        self.changed.emit()
        _call(asked, answer)

    def close(self) -> None:
        """The window's session is ending: every browser download still waiting goes on in the
        browser (unpaused), and later questions are answered the same way at once."""
        self._closed = True
        waiting, self._queue = self._queue, []
        for asked in waiting:
            _call(asked, Answer(moltrex=False))
        if waiting:
            self.changed.emit()


def _call(asked: _Asked, answer: Answer) -> None:
    try:
        asked.answered(answer)
    except Exception:  # the asker's bug must not take the window down
        log.exception("Answering %s failed", asked.question.key)
