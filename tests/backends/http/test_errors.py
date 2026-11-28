# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP, network and disk failures map to the right ErrorKind (D12)."""

from __future__ import annotations

import errno

import pytest

from moltrex.backends.http.errors import disk_kind, http_error, retry_after
from moltrex.core.failures import ErrorKind


def test_a_full_drive_and_a_fat32_limit_are_told_apart() -> None:
    assert disk_kind(OSError(errno.ENOSPC, "No space left")) is ErrorKind.DISK_FULL
    assert disk_kind(OSError(errno.EFBIG, "File too large")) is ErrorKind.TOO_BIG_FOR_DRIVE
    assert disk_kind(OSError(errno.EROFS, "Read-only")) is ErrorKind.PERMISSION
    assert disk_kind(OSError(errno.EACCES, "Denied")) is ErrorKind.PERMISSION
    assert disk_kind(OSError(errno.EIO, "I/O error")) is ErrorKind.DISK
    if hasattr(errno, "EDQUOT"):
        assert disk_kind(OSError(errno.EDQUOT, "Quota")) is ErrorKind.DISK_FULL


@pytest.mark.parametrize(
    ("status", "kind", "retryable"),
    [
        (401, ErrorKind.NEEDS_PASSWORD, False),
        (403, ErrorKind.NEEDS_SIGN_IN, False),
        (404, ErrorKind.NOT_FOUND, False),
        (407, ErrorKind.PROXY_REFUSED, False),
        (410, ErrorKind.LINK_EXPIRED, False),
        (416, ErrorKind.BAD_RANGE, False),
        (429, ErrorKind.SLOW_DOWN, True),
        (500, ErrorKind.SERVER_ERROR, True),
        (503, ErrorKind.SERVER_ERROR, True),
        (400, ErrorKind.HTTP_OTHER, False),
        (451, ErrorKind.HTTP_OTHER, False),
    ],
)
def test_statuses(status: int, kind: ErrorKind, retryable: bool) -> None:
    error = http_error(status, "Reason")
    assert error.error.kind is kind and error.retryable is retryable
    assert error.error.detail == f"HTTP {status} Reason"  # the code lives under "Details" only


# --- Retry-After --------------------------------------------------------------------------------

NOW = 1_800_000_000.0  # a fixed Unix time: 2027-01-15 08:00:00 UTC


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("120", 120.0),
        (" 0 ", 0.0),
        ("Fri, 15 Jan 2027 08:02:00 GMT", 120.0),  # an HTTP date, two minutes from NOW
        ("Fri, 15 Jan 2027 07:00:00 GMT", 0.0),  # already past: go now
        ("15 Jan 2027 08:01:00 -0000", 60.0),  # a sloppy but readable date
        ("-5", None),
        ("1.5", None),
        ("soon", None),
        ("٣", None),  # a non-ASCII digit is not a number of seconds
        ("", None),
        (None, None),
    ],
)
def test_retry_after(header: str | None, seconds: float | None) -> None:
    assert retry_after(header, NOW) == seconds


def test_only_retryable_errors_carry_a_wait() -> None:
    assert http_error(429, "Too Many", 30.0).retry_after == 30.0
    assert http_error(503, "Busy", 30.0).retry_after == 30.0
    assert http_error(404, "Not Found", 30.0).retry_after is None  # nothing to wait for
