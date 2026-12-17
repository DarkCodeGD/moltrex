# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser's question, "Download with Moltrex?" (D57): what the app asks about a caught
download, and the answer.

The browser side (`side.py`) asks through an `Asker`. The desktop window is one
(`ui/questions.py`), lent to it by the composition root once the window's session is up. This
module is the contract between the two, so neither imports the other.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

Family = Literal["firefox", "chromium", "other"]


@dataclass(frozen=True, slots=True)
class Question:
    key: str  # unique while it's asked: which session's which catch
    url: str
    filename: str  # what the browser would call it ("" if it doesn't know yet)
    size: int | None  # bytes; None when the server didn't say
    site: str  # what "Do the same for <site>" means (`site_of`)
    browser: Family


@dataclass(frozen=True, slots=True)
class Answer:
    moltrex: bool  # True: Moltrex downloads it; False: the browser keeps its copy
    category: str = ""  # Moltrex's folder: "" = sorted by type, or a category key ("videos")
    folder: str = ""  # ... or a folder the user picked (a path; wins over category)
    remember: bool = False  # make it an Always (or Never) rule for `Question.site`


class Asker(Protocol):
    """Who asks the user. Both methods are safe from any thread, and `answered` is called
    exactly once per question unless it's withdrawn first."""

    def ask(self, question: Question, answered: Callable[[Answer], None]) -> None: ...

    def withdraw(self, key: str) -> None: ...


class AskRelay:
    """The `Asker` the browser side keeps from the start; the window lends it the real one
    (`ui/questions.py`) while it's up. With nobody to ask, the browser keeps its download at
    once, so it never sits paused waiting for a window that isn't there."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._target: Asker | None = None

    def set(self, target: Asker | None) -> None:
        with self._lock:
            self._target = target

    def ask(self, question: Question, answered: Callable[[Answer], None]) -> None:
        with self._lock:
            target = self._target
        if target is None:
            log.info("A browser download came while no window can ask: the browser keeps it")
            answered(Answer(moltrex=False))
        else:
            target.ask(question, answered)

    def withdraw(self, key: str) -> None:
        with self._lock:
            target = self._target
        if target is not None:
            target.withdraw(key)


def site_of(url: str, page_url: str = "", referrer: str = "") -> str:
    """The site a download belongs to, as people think of it: the page it was clicked on (a
    GitHub release is github.com's, though its file comes from another host), else the
    referrer, else the file's own host. Without "www.": a rule covers subdomains anyway."""
    for candidate in (page_url, referrer, url):
        if host := host_of(candidate):
            return host.removeprefix("www.")
    return ""


def host_of(url: str | None) -> str:
    """The host in an address, lower case; "" when there's none, or the address is broken."""
    if not url:
        return ""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:  # "http://[", say
        return ""
