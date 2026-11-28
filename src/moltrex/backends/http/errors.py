# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP and network failures as plain sentences, with "is it worth retrying?" attached.

This is a first cut. The error-taxonomy item (Round E, D12) turns the `kind` strings into an
`ErrorKind` enum with a suggested action each, and the stored values stay the same.
"""

from __future__ import annotations

import asyncio
import errno

import aiohttp
from aiohttp_socks import ProxyConnectionError, ProxyTimeoutError

from moltrex.core.downloader import DownloadError
from moltrex.core.job import JobError

_STATUS = {
    401: ("http_401", "This site needs a username and password.", False),
    403: ("http_403", "This link needs you to be signed in, or it has expired.", False),
    407: (
        "proxy_refused",
        "The proxy needs a username and password. Check the proxy setting.",
        False,
    ),
    404: ("http_404", "The file isn't on the server any more.", False),
    410: ("http_410", "This download link has expired.", False),
    416: ("http_416", "The server says the file is smaller than expected.", False),
    429: ("http_429", "The server is busy and asked us to slow down.", True),
}


def http_error(status: int, reason: str | None = None) -> DownloadError:
    kind, message, retryable = _STATUS.get(
        status,
        ("http_5xx", "The server had a problem. Moltrex will try again.", True)
        if status >= 500
        else (f"http_{status}", f"The server refused the download (error {status}).", False),
    )
    return DownloadError(
        JobError(kind, message, f"HTTP {status} {reason or ''}".strip()), retryable=retryable
    )


def network_error(exc: BaseException) -> DownloadError:
    """Map an aiohttp / socket exception. Everything here is worth retrying."""
    if isinstance(
        exc, (aiohttp.ClientProxyConnectionError, ProxyConnectionError, ProxyTimeoutError)
    ):
        kind, message = "proxy", "Can't connect to the proxy. Check the proxy setting."
    elif isinstance(exc, aiohttp.ClientConnectorDNSError):
        kind, message = "dns", "Can't find the server. Check the link and your internet connection."
    elif isinstance(exc, aiohttp.ClientConnectorError):
        kind, message = "refused", "Can't connect to the server."
    elif isinstance(exc, (asyncio.TimeoutError, aiohttp.ServerTimeoutError)):
        kind, message = "timeout", "The server stopped responding."
    else:
        kind, message = "network", "The connection dropped."
    return DownloadError(JobError(kind, message, f"{type(exc).__name__}: {exc}"), retryable=True)


def disk_error(exc: OSError) -> DownloadError:
    if exc.errno == errno.ENOSPC:
        kind, message = "disk_full", "The drive is full."
    elif exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        kind, message = "permission", "Moltrex isn't allowed to write to the download folder."
    else:
        kind, message = "disk", "Moltrex couldn't write the file."
    return DownloadError(JobError(kind, message, f"{type(exc).__name__}: {exc}"), retryable=False)


def changed_on_server(detail: str) -> DownloadError:
    """The server's file isn't the one we started; the engine restarts from zero instead."""
    return DownloadError(
        JobError("changed", "The file changed on the server.", detail), retryable=True
    )


def proxy_refused(detail: str) -> DownloadError:
    """The proxy answered but said no: a wrong password won't fix itself, so no retries."""
    return DownloadError(
        JobError(
            "proxy_refused", "The proxy refused the connection. Check the proxy setting.", detail
        ),
        retryable=False,
    )
