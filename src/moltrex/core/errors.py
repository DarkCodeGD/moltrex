# SPDX-License-Identifier: GPL-3.0-or-later
"""Errors the core raises at callers (UI, IPC, plugins). Messages are plain sentences (golden
rule 6), so a caller can show `str(error)` to the user as-is."""

from __future__ import annotations


class CoreError(Exception):
    """Base class: something the user asked for can't be done, and here's why in plain words."""


class UnknownJobError(CoreError, KeyError):
    def __init__(self, job_id: str) -> None:
        super().__init__("That download isn't in the list any more.")
        self.job_id = job_id

    def __str__(self) -> str:  # KeyError would otherwise wrap the message in quotes
        return str(self.args[0])


class UnsupportedUrlError(CoreError, ValueError):
    def __init__(self, url: str) -> None:
        super().__init__("Moltrex can't download this kind of link yet.")
        self.url = url


class InvalidActionError(CoreError, ValueError):
    """E.g. pausing a download that already finished."""


class TrashError(CoreError):
    """Some finished files couldn't go to the Trash; their entries stay in the list."""

    def __init__(self, count: int) -> None:
        super().__init__(
            "Moltrex couldn't move this file to the Trash, so it's still in the list."
            if count == 1
            else f"Moltrex couldn't move {count} files to the Trash, so they're still in the list."
        )
        self.count = count
