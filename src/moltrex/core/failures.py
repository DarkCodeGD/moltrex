# SPDX-License-Identifier: GPL-3.0-or-later
"""Every way a download can fail, in one table: what to tell the user and what they can do (D12).

Backends only decide the `ErrorKind` (and keep the raw facts as a `JobError.detail`, shown
under "Details"). The words live here, so every backend says the same thing the same way, and
each is marked for translation (D54): the UI shows them translated, looked up by kind. Each
kind also names a `Fix`: the button the UI offers next to the message.

The kinds' values are what the queue file stores. Never change or reuse one: add a new kind.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from moltrex.core.words import QT_TRANSLATE_NOOP


class ErrorKind(enum.StrEnum):
    # the network
    DNS = "dns"
    REFUSED = "refused"
    TIMEOUT = "timeout"
    NETWORK = "network"
    PROXY = "proxy"
    PROXY_REFUSED = "proxy_refused"
    # the server's answer
    NEEDS_PASSWORD = "http_401"  # noqa: S105 - a kind's name, not a password
    NEEDS_SIGN_IN = "http_403"
    NOT_FOUND = "http_404"
    LINK_EXPIRED = "http_410"
    BAD_RANGE = "http_416"
    SLOW_DOWN = "http_429"
    SERVER_ERROR = "http_5xx"
    HTTP_OTHER = "http_other"
    REDIRECT_LOOP = "redirect_loop"
    BAD_REDIRECT = "bad_redirect"
    CHANGED = "changed"
    # the disk
    DISK_FULL = "disk_full"
    TOO_BIG_FOR_DRIVE = "too_big"
    PERMISSION = "permission"
    DISK = "disk"
    # Moltrex itself
    BACKEND_MISSING = "backend_missing"
    INTERNAL = "internal"

    @classmethod
    def _missing_(cls, value: object) -> ErrorKind:
        """A stored kind this version doesn't know (e.g. a first-cut "http_400"): degrade, never
        refuse to load the queue over it."""
        if isinstance(value, str) and value.startswith("http_"):
            return cls.HTTP_OTHER
        return cls.INTERNAL


class Fix(enum.StrEnum):
    """The one thing the UI offers to do about an error."""

    RETRY = "retry"  # try again (it resumes where it stopped)
    RESTART = "restart"  # start over from zero
    OPEN_IN_BROWSER = "open_in_browser"  # the site needs a human: sign in, get a fresh link
    ENTER_PASSWORD = "enter_password"  # noqa: S105 - ask for the site's username and password
    CHOOSE_FOLDER = "choose_folder"  # pick another download folder
    PROXY_SETTINGS = "proxy_settings"  # open the proxy settings
    REPORT_BUG = "report_bug"  # copy a (scrubbed) bug report


@dataclass(frozen=True, slots=True)
class Explanation:
    message: str  # what happened, one plain sentence
    action: str  # what the user can do about it, one plain sentence
    fix: Fix


EXPLAIN: dict[ErrorKind, Explanation] = {
    ErrorKind.DNS: Explanation(
        QT_TRANSLATE_NOOP("Core", "Can't find the server."),
        QT_TRANSLATE_NOOP("Core", "Check the link and your internet connection, then try again."),
        Fix.RETRY,
    ),
    ErrorKind.REFUSED: Explanation(
        QT_TRANSLATE_NOOP("Core", "Can't connect to the server."),
        QT_TRANSLATE_NOOP("Core", "The site may be down. Try again in a while."),
        Fix.RETRY,
    ),
    ErrorKind.TIMEOUT: Explanation(
        QT_TRANSLATE_NOOP("Core", "The server stopped responding."),
        QT_TRANSLATE_NOOP("Core", "Try again in a while. The download continues where it stopped."),
        Fix.RETRY,
    ),
    ErrorKind.NETWORK: Explanation(
        QT_TRANSLATE_NOOP("Core", "The connection dropped."),
        QT_TRANSLATE_NOOP(
            "Core",
            "Check your internet connection, then try again. "
            "The download continues where it stopped.",
        ),
        Fix.RETRY,
    ),
    ErrorKind.PROXY: Explanation(
        QT_TRANSLATE_NOOP("Core", "Can't connect to the proxy."),
        QT_TRANSLATE_NOOP("Core", "Check the proxy address in Settings, or switch the proxy off."),
        Fix.PROXY_SETTINGS,
    ),
    ErrorKind.PROXY_REFUSED: Explanation(
        QT_TRANSLATE_NOOP("Core", "The proxy refused the connection."),
        QT_TRANSLATE_NOOP("Core", "Check the proxy's username and password in Settings."),
        Fix.PROXY_SETTINGS,
    ),
    ErrorKind.NEEDS_PASSWORD: Explanation(
        QT_TRANSLATE_NOOP("Core", "This site needs a username and password."),
        QT_TRANSLATE_NOOP("Core", "Enter them, and Moltrex will try again."),
        Fix.ENTER_PASSWORD,
    ),
    ErrorKind.NEEDS_SIGN_IN: Explanation(
        QT_TRANSLATE_NOOP("Core", "This link needs you to be signed in, or it has expired."),
        QT_TRANSLATE_NOOP(
            "Core", "Sign in on the website, then start the download from your browser again."
        ),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.NOT_FOUND: Explanation(
        QT_TRANSLATE_NOOP("Core", "The file isn't on the server any more."),
        QT_TRANSLATE_NOOP("Core", "Check the link, or look for a newer one on the website."),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.LINK_EXPIRED: Explanation(
        QT_TRANSLATE_NOOP("Core", "This download link has expired."),
        QT_TRANSLATE_NOOP("Core", "Get a fresh link from the website."),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.BAD_RANGE: Explanation(
        QT_TRANSLATE_NOOP("Core", "The server says the file is smaller than expected."),
        QT_TRANSLATE_NOOP("Core", "Start the download again from the beginning."),
        Fix.RESTART,
    ),
    ErrorKind.SLOW_DOWN: Explanation(
        QT_TRANSLATE_NOOP("Core", "The server asked Moltrex to slow down."),
        QT_TRANSLATE_NOOP(
            "Core", "Try again in a few minutes. Fewer connections per download can help."
        ),
        Fix.RETRY,
    ),
    ErrorKind.SERVER_ERROR: Explanation(
        QT_TRANSLATE_NOOP("Core", "The server had a problem."),
        QT_TRANSLATE_NOOP("Core", "It's not on your side. Try again in a while."),
        Fix.RETRY,
    ),
    ErrorKind.HTTP_OTHER: Explanation(
        QT_TRANSLATE_NOOP("Core", "The server refused the download."),
        QT_TRANSLATE_NOOP("Core", "Check the link, or try again from your browser."),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.REDIRECT_LOOP: Explanation(
        QT_TRANSLATE_NOOP("Core", "The link keeps redirecting and never reaches the file."),
        QT_TRANSLATE_NOOP(
            "Core", "Open it in your browser: the site may want you to sign in first."
        ),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.BAD_REDIRECT: Explanation(
        QT_TRANSLATE_NOOP("Core", "The link sends Moltrex somewhere it can't follow."),
        QT_TRANSLATE_NOOP("Core", "Open it in your browser and start the download from there."),
        Fix.OPEN_IN_BROWSER,
    ),
    ErrorKind.CHANGED: Explanation(
        QT_TRANSLATE_NOOP("Core", "The file changed on the server."),
        QT_TRANSLATE_NOOP("Core", "Start again to get the new version."),
        Fix.RESTART,
    ),
    ErrorKind.DISK_FULL: Explanation(
        QT_TRANSLATE_NOOP("Core", "The drive is full."),
        QT_TRANSLATE_NOOP("Core", "Free up some space and try again, or choose another folder."),
        Fix.CHOOSE_FOLDER,
    ),
    ErrorKind.TOO_BIG_FOR_DRIVE: Explanation(
        QT_TRANSLATE_NOOP("Core", "The file is too big for this drive."),
        QT_TRANSLATE_NOOP(
            "Core",
            "This drive can't hold files over 4 GB (it uses FAT32). "
            "Choose a folder on another drive.",
        ),
        Fix.CHOOSE_FOLDER,
    ),
    ErrorKind.PERMISSION: Explanation(
        QT_TRANSLATE_NOOP("Core", "Moltrex isn't allowed to write to the download folder."),
        QT_TRANSLATE_NOOP("Core", "Choose another folder, or check this folder's permissions."),
        Fix.CHOOSE_FOLDER,
    ),
    ErrorKind.DISK: Explanation(
        QT_TRANSLATE_NOOP("Core", "Moltrex couldn't write the file."),
        QT_TRANSLATE_NOOP("Core", "Check that the drive is still connected, then try again."),
        Fix.RETRY,
    ),
    ErrorKind.BACKEND_MISSING: Explanation(
        QT_TRANSLATE_NOOP("Core", "This download needs a part of Moltrex that isn't installed."),
        QT_TRANSLATE_NOOP("Core", "Reinstall or update Moltrex."),
        Fix.REPORT_BUG,
    ),
    ErrorKind.INTERNAL: Explanation(
        QT_TRANSLATE_NOOP("Core", "Something went wrong inside Moltrex."),
        QT_TRANSLATE_NOOP("Core", "Try again. If it keeps happening, please report it."),
        Fix.REPORT_BUG,
    ),
}
