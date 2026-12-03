# SPDX-License-Identifier: GPL-3.0-or-later
"""The bug report the error card copies: useful, and nothing private (golden rule 4)."""

from __future__ import annotations

from moltrex import __version__
from moltrex.core.failures import ErrorKind
from moltrex.core.job import Job, JobError, JobState
from moltrex.ui.report import bug_report

SECRET_URL = "https://bob:hunter2@cdn.example.com/private/holiday-photos.zip?token=s3cr3t&sig=abc"


def failed(url: str = SECRET_URL) -> Job:
    return Job.create(
        url,
        now=0.0,
        state=JobState.FAILED,
        filename="holiday-photos.zip",
        target_dir="/home/bob/Downloads",
        error=JobError(ErrorKind.INTERNAL, "RuntimeError: boom"),
    )


def test_it_says_what_a_developer_needs() -> None:
    text = bug_report(failed(), system="Fedora Linux 44 (KDE, wayland)")
    assert text.startswith(f"Moltrex {__version__}\n")
    assert "System: Fedora Linux 44 (KDE, wayland)" in text
    assert "Website: https://cdn.example.com" in text
    assert "Problem: internal (Something went wrong inside Moltrex.)" in text
    assert "Details: RuntimeError: boom" in text


def test_it_never_carries_the_link_file_or_account() -> None:
    text = bug_report(failed(), system="x")
    for private in ("hunter2", "bob", "s3cr3t", "token", "private", "holiday", "Downloads"):
        assert private not in text, private


def test_a_strange_link_still_makes_a_report() -> None:
    assert "Website: magnet" in bug_report(failed("magnet:?xt=urn:btih:abc"), system="x")
