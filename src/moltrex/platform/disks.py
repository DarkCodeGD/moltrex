# SPDX-License-Identifier: GPL-3.0-or-later
"""Facts about the drive a download goes to: free space, the largest file it can hold, and a
cheap way to reserve space for a file up front (D32). Golden rule 8: OS code lives here.
"""

from __future__ import annotations

import ctypes
import errno
import functools
import logging
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

log = logging.getLogger(__name__)

#: FAT12/16/32 store a file's size in 32 bits: the largest file is 4 GiB minus one byte.
FAT_MAX_FILE = 2**32 - 1
_FAT_TYPES = frozenset({"vfat", "msdos", "fat", "umsdos", "fat32", "fat16", "fat12"})


def free_bytes(folder: Path) -> int:
    """Space an ordinary user may still write in `folder` (what `df` shows as available)."""
    return shutil.disk_usage(folder).free


def max_file_size(folder: Path) -> int | None:
    """The biggest single file the drive holding `folder` can store, or None for "no limit
    that matters". Only FAT has one worth checking (a 4 GB ISO to a USB stick); exFAT, NTFS and
    every Linux filesystem allow far bigger files than anyone downloads."""
    fstype = filesystem_type(folder)
    return FAT_MAX_FILE if fstype is not None and fstype.lower() in _FAT_TYPES else None


def filesystem_type(folder: Path) -> str | None:
    """ "btrfs", "vfat", "NTFS", ... for the drive holding `folder`; None if it can't be told."""
    try:
        if sys.platform.startswith("linux"):
            text = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
            return fstype_from_mountinfo(text, os.path.realpath(folder))
        if sys.platform == "win32":
            return _windows_fstype(folder)
    except OSError as exc:
        log.debug("can't tell the filesystem of %s: %s", folder, exc)
    return None


def fstype_from_mountinfo(mountinfo: str, path: str) -> str | None:
    """The filesystem type of the mount holding `path` (absolute, symlinks resolved), from the
    text of /proc/self/mountinfo: the longest mount point that contains it wins."""
    best: tuple[int, str] | None = None
    for line in mountinfo.splitlines():
        fields, sep, rest = line.partition(" - ")
        parts = fields.split()
        if not sep or len(parts) < 5 or not rest.split():
            continue
        mount = _unescape(parts[4])
        inside = path == mount or path.startswith(mount.rstrip("/") + "/")
        if inside and (best is None or len(mount) >= best[0]):  # later lines stack on top
            best = (len(mount), rest.split()[0])
    return best[1] if best else None


def _unescape(field: str) -> str:
    r"""mountinfo writes a space as \040, a tab as \011, a newline as \012, a backslash as \134."""
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        field = field.replace(code, char)
    return field


def _windows_fstype(folder: Path) -> str | None:  # pragma: no cover - runs on the Windows CI
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    volume = ctypes.create_unicode_buffer(261)
    if not kernel32.GetVolumePathNameW(str(folder), volume, len(volume)):
        return None
    name = ctypes.create_unicode_buffer(261)
    ok = kernel32.GetVolumeInformationW(volume, None, 0, None, None, None, name, len(name))
    return name.value if ok else None


# --- reserving space --------------------------------------------------------------------------


def reserve(fd: int, size: int) -> bool:
    """Reserve `size` bytes on disk for the open file `fd`, so the space is really ours: a full
    drive fails now, not at 80%, and parallel downloads can't promise each other the same free
    space. True if reserved; False where it can't be done cheaply (then the file stays sparse,
    and a full drive is reported when a write fails).

    Uses Linux's fallocate(2) directly, never glibc's posix_fallocate: where the filesystem
    can't allocate (some FAT and FUSE drives, ZFS), posix_fallocate silently falls back to
    writing every block, which takes minutes on a USB stick. Raises OSError (ENOSPC, EFBIG)
    when the drive says no."""
    fallocate = _fallocate()
    if fallocate is None or size <= 0:
        return False
    if fallocate(fd, 0, 0, size) == 0:
        return True
    err = ctypes.get_errno()
    if err in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):  # this filesystem can't: fine
        return False
    raise OSError(err, os.strerror(err))


@functools.cache
def _fallocate() -> Callable[[int, int, int, int], int] | None:
    """libc's fallocate(2), looked up once; None off Linux."""
    if not sys.platform.startswith("linux"):
        return None
    libc = ctypes.CDLL(None, use_errno=True)  # the C library Python itself runs on
    func = getattr(libc, "fallocate64", None) or getattr(libc, "fallocate", None)
    if func is None:
        return None
    func.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_int64, ctypes.c_int64)
    func.restype = ctypes.c_int
    return cast(Callable[[int, int, int, int], int], func)
