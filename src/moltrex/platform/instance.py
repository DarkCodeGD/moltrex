# SPDX-License-Identifier: GPL-3.0-or-later
"""One Moltrex per user session: an exclusive lock on a file in the runtime dir (D35).

Whoever holds the lock is *the* Moltrex: it serves the local socket, and a second launch
(`moltrex <url>`) forwards to it instead of starting a second queue on the same database.

Why a lock and not "is the socket there?": two launches at the same moment would both see no
server, both delete the "stale" socket and both bind, and one would end up orphaned. The lock is
released by the kernel when the process dies, crash or kill -9 included, so a stale lock can't
exist and a stale socket file can safely be replaced by the lock's holder.

Golden rule 8: `flock` on Linux and macOS, `msvcrt.locking` on Windows.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

LOCK_NAME = "moltrex.lock"

#: Where the desktop's launcher leaves a focus permission for the app it starts (the Wayland
#: xdg-activation protocol; Plasma and GNOME both set it). A second launch passes it to the
#: running Moltrex, whose window may then take the focus instead of only flashing in the
#: taskbar. Qt's Wayland plugin reads it from the environment when activating a window.
ACTIVATION_TOKEN = "XDG_ACTIVATION_TOKEN"  # noqa: S105 - a variable's name, not a secret


class InstanceLock:
    """Held for the life of the running app; `release()` (or process exit) lets go."""

    def __init__(self, fd: int, path: Path) -> None:
        self._fd: int | None = fd
        self.path = path

    @property
    def held(self) -> bool:
        return self._fd is not None

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            _unlock(fd)
        finally:
            os.close(fd)


def acquire(folder: Path) -> InstanceLock | None:
    """Take the lock in `folder` (created 0700 if missing). None if another Moltrex holds it."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / LOCK_NAME
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        _lock(fd)
    except OSError:  # BlockingIOError on Unix, PermissionError on Windows: someone has it
        os.close(fd)
        return None
    return InstanceLock(fd, path)


if sys.platform == "win32":  # pragma: no cover - runs on the Windows CI
    import msvcrt

    def _lock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
