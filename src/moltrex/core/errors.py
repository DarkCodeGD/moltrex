# SPDX-License-Identifier: GPL-3.0-or-later
"""Errors the core raises at callers (UI, IPC, plugins). Each carries its plain sentence (golden
rule 6) as `Words` (D54): the UI shows it translated, and `str(error)` is the English, for logs
and the IPC protocol."""

from __future__ import annotations

from moltrex.core.words import QT_TRANSLATE_NOOP, Plural, Words


class CoreError(Exception):
    """Base class: something the user asked for can't be done, and here's why in plain words."""

    def __init__(self, words: Words | str) -> None:
        """`words`: a `Words`, or the sentence itself inside `QT_TRANSLATE_NOOP("Core", ...)`."""
        self.words = words if isinstance(words, Words) else Words(words)
        super().__init__(str(self.words))

    def __str__(self) -> str:  # KeyError would otherwise wrap the message in quotes
        return str(self.words)


class UnknownJobError(CoreError, KeyError):
    def __init__(self, job_id: str) -> None:
        super().__init__(QT_TRANSLATE_NOOP("Core", "That download isn't in the list any more."))
        self.job_id = job_id


class UnsupportedUrlError(CoreError, ValueError):
    def __init__(self, url: str) -> None:
        super().__init__(QT_TRANSLATE_NOOP("Core", "Moltrex can't download this kind of link yet."))
        self.url = url


class InvalidActionError(CoreError, ValueError):
    """E.g. pausing a download that already finished."""


class TrashError(CoreError):
    """Some finished files couldn't go to the Trash; their entries stay in the list."""

    def __init__(self, count: int) -> None:
        if count == 1:
            text = QT_TRANSLATE_NOOP(
                "Core", "Moltrex couldn't move this file to the Trash, so it's still in the list."
            )
            super().__init__(text)
        else:
            words = Plural.translate(
                "Core",
                "Moltrex couldn't move %n files to the Trash, so they're still in the list.",
                None,
                count,
            )
            super().__init__(words)
        self.count = count
