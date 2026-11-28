# SPDX-License-Identifier: GPL-3.0-or-later
"""The error taxonomy (D12): every kind has plain words and a fix, and stored values never move."""

from __future__ import annotations

import re

import pytest

from moltrex.core.failures import EXPLAIN, ErrorKind, Fix
from moltrex.core.job import JobError

# What the queue file stores. Changing one orphans it in every existing queue: add, never edit.
STORED_VALUES = {
    "dns", "refused", "timeout", "network", "proxy", "proxy_refused",
    "http_401", "http_403", "http_404", "http_410", "http_416", "http_429", "http_5xx",
    "http_other", "redirect_loop", "bad_redirect", "changed",
    "disk_full", "too_big", "permission", "disk", "backend_missing", "internal",
}  # fmt: skip


def test_stored_values_never_change() -> None:
    assert {k.value for k in ErrorKind} == STORED_VALUES


def test_every_kind_is_explained() -> None:
    assert set(EXPLAIN) == set(ErrorKind)


@pytest.mark.parametrize("kind", list(ErrorKind))
def test_the_words_are_plain_sentences(kind: ErrorKind) -> None:
    """Golden rule 6: codes and jargon live under "Details", never in the message."""
    text = EXPLAIN[kind]
    for sentence in (text.message, text.action):
        assert sentence[0].isupper() and sentence.endswith("."), sentence
        assert len(sentence) <= 120, sentence
        assert not re.search(r"\b(HTTP|errno|E[A-Z]{3,}|[1-5]\d\d)\b", sentence), sentence
        assert not re.search(r"(?i)\b(exception|traceback|socket|backend|null)\b", sentence)


def test_a_job_error_speaks_through_the_table() -> None:
    error = JobError(ErrorKind.NEEDS_SIGN_IN, "HTTP 403 Forbidden")
    assert error.message == "This link needs you to be signed in, or it has expired."
    assert error.action.startswith("Sign in on the website")
    assert error.fix is Fix.OPEN_IN_BROWSER
    assert error.kind == "http_403"  # a StrEnum: equal to what's stored


@pytest.mark.parametrize(
    ("stored", "kind"),
    [
        ("http_403", ErrorKind.NEEDS_SIGN_IN),
        ("http_400", ErrorKind.HTTP_OTHER),  # a first-cut kind from before the taxonomy
        ("http_418", ErrorKind.HTTP_OTHER),
        ("from_the_future", ErrorKind.INTERNAL),  # never refuse to load the queue over a kind
    ],
)
def test_unknown_stored_kinds_degrade_instead_of_failing(stored: str, kind: ErrorKind) -> None:
    assert ErrorKind(stored) is kind


@pytest.mark.parametrize(
    ("kind", "fix"),
    [
        (ErrorKind.NEEDS_PASSWORD, Fix.ENTER_PASSWORD),
        (ErrorKind.DISK_FULL, Fix.CHOOSE_FOLDER),
        (ErrorKind.TOO_BIG_FOR_DRIVE, Fix.CHOOSE_FOLDER),
        (ErrorKind.PROXY, Fix.PROXY_SETTINGS),
        (ErrorKind.CHANGED, Fix.RESTART),
        (ErrorKind.NETWORK, Fix.RETRY),
        (ErrorKind.INTERNAL, Fix.REPORT_BUG),
    ],
)
def test_each_kind_offers_the_fix_that_helps(kind: ErrorKind, fix: Fix) -> None:
    assert EXPLAIN[kind].fix is fix
