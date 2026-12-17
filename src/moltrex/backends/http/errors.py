# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP, network and disk failures mapped to an `ErrorKind`, with "is it worth retrying?" attached.

The words the user sees come from `core.failures` (D12); this module only decides the kind and
keeps the raw facts for "Details".
"""

from __future__ import annotations

import asyncio
import email.utils
import errno
from datetime import UTC

import aiohttp
from aiohttp_socks import ProxyConnectionError, ProxyTimeoutError

from moltrex.core.downloader import DownloadError
from moltrex.core.failures import ErrorKind
from moltrex.core.job import JobError

# status -> (kind, worth retrying?)
_STATUS: dict[int, tuple[ErrorKind, bool]] = {
    401: (ErrorKind.NEEDS_PASSWORD, False),
    403: (ErrorKind.NEEDS_SIGN_IN, False),
    404: (ErrorKind.NOT_FOUND, False),
    407: (ErrorKind.PROXY_REFUSED, False),  # the proxy wants a password we don't have
    410: (ErrorKind.LINK_EXPIRED, False),
    416: (ErrorKind.BAD_RANGE, False),
    429: (ErrorKind.SLOW_DOWN, True),
}


#: "Too many requests" and "temporarily unavailable": the server is busy, not broken.
BUSY = frozenset({429, 503})


def http_error(
    status: int, reason: str | None = None, retry_after: float | None = None
) -> DownloadError:
    kind, retryable = _STATUS.get(
        status, (ErrorKind.SERVER_ERROR, True) if status >= 500 else (ErrorKind.HTTP_OTHER, False)
    )
    return DownloadError(
        JobError(kind, f"HTTP {status} {reason or ''}".strip()),
        retryable=retryable,
        retry_after=retry_after if retryable else None,
    )


def retry_after(value: str | None, now: float) -> float | None:
    """A Retry-After header in seconds from `now` (a Unix time): either a number of seconds or
    an HTTP date. None when it's missing or unreadable; a date in the past is 0."""
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(int(value))
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, when.timestamp() - now)


def network_error(exc: BaseException) -> DownloadError:
    """Map an aiohttp / socket exception. Everything here is worth retrying."""
    if isinstance(
        exc, (aiohttp.ClientProxyConnectionError, ProxyConnectionError, ProxyTimeoutError)
    ):
        kind = ErrorKind.PROXY
    elif isinstance(exc, aiohttp.ClientConnectorDNSError):
        kind = ErrorKind.DNS
    elif isinstance(exc, aiohttp.ClientConnectorError):
        kind = ErrorKind.REFUSED
    elif isinstance(exc, (asyncio.TimeoutError, aiohttp.ServerTimeoutError)):
        kind = ErrorKind.TIMEOUT
    else:
        kind = ErrorKind.NETWORK
    return DownloadError(JobError(kind, f"{type(exc).__name__}: {exc}"), retryable=True)


def disk_kind(exc: OSError) -> ErrorKind:
    if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):  # full drive or quota
        return ErrorKind.DISK_FULL
    if exc.errno == errno.EFBIG:  # FAT32's 4 GB limit, hit while writing
        return ErrorKind.TOO_BIG_FOR_DRIVE
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return ErrorKind.PERMISSION
    return ErrorKind.DISK


def disk_error(exc: OSError) -> DownloadError:
    return DownloadError(JobError(disk_kind(exc), f"{type(exc).__name__}: {exc}"), retryable=False)


def changed_on_server(detail: str) -> DownloadError:
    """The server's file isn't the one we started; the engine restarts from zero instead."""
    return DownloadError(JobError(ErrorKind.CHANGED, detail), retryable=True)


def link_expired(detail: str) -> DownloadError:
    """The link no longer leads to the file. Retrying it can't help; a new link can (D73)."""
    return DownloadError(JobError(ErrorKind.LINK_EXPIRED, detail), retryable=False)


def proxy_refused(detail: str) -> DownloadError:
    """The proxy answered but said no: a wrong password won't fix itself, so no retries."""
    return DownloadError(JobError(ErrorKind.PROXY_REFUSED, detail), retryable=False)


def internal(detail: str) -> DownloadError:
    """A Moltrex bug caught in the act: failing beats a silently corrupt file."""
    return DownloadError(JobError(ErrorKind.INTERNAL, detail), retryable=False)
