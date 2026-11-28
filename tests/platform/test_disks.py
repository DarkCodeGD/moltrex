# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive facts: filesystem type, FAT's 4 GB limit, free space, real space reservation (D32)."""

from __future__ import annotations

import ctypes
import errno
import sys
from pathlib import Path

import pytest

from moltrex.platform import disks

MOUNTINFO = r"""22 1 0:21 / / rw,relatime shared:1 - btrfs /dev/nvme0n1p3 rw,compress=zstd:1
30 22 0:25 / /scratch rw,nosuid shared:5 - tmpfs tmpfs rw
41 22 8:17 / /run/media/me/USB\040STICK rw,nosuid shared:9 - vfat /dev/sdb1 rw,fmask=0022
42 22 8:18 / /run/media/me/BIG rw,nosuid shared:10 - exfat /dev/sdc1 rw
43 22 8:19 / /home/me/Downloads/Videos rw shared:11 - ext4 /dev/sdd1 rw
50 22 8:20 / /mnt rw shared:12 - ext4 /dev/sde1 rw
51 50 8:21 / /mnt rw shared:13 - vfat /dev/sdf1 rw
garbage line without a separator
"""


@pytest.mark.parametrize(
    ("path", "fstype"),
    [
        ("/home/me/Downloads", "btrfs"),
        ("/scratch/x", "tmpfs"),
        ("/scratch", "tmpfs"),
        ("/scratchpad/x", "btrfs"),  # a prefix of the name isn't a parent folder
        ("/run/media/me/USB STICK/iso", "vfat"),  # \040 is a space
        ("/run/media/me/BIG/movie.mkv", "exfat"),
        ("/home/me/Downloads/Videos/a.mp4", "ext4"),  # the deepest mount wins
        ("/mnt/stick/a.iso", "vfat"),  # mounted over /mnt later: it hides the first one
    ],
)
def test_the_mount_holding_a_path_names_its_filesystem(path: str, fstype: str) -> None:
    assert disks.fstype_from_mountinfo(MOUNTINFO, path) == fstype


def test_only_fat_has_a_file_size_limit_worth_checking(monkeypatch: pytest.MonkeyPatch) -> None:
    for fstype, limit in [("vfat", 2**32 - 1), ("FAT32", 2**32 - 1), ("exfat", None),
                          ("NTFS", None), ("btrfs", None), (None, None)]:  # fmt: skip
        monkeypatch.setattr(disks, "filesystem_type", lambda folder, t=fstype: t)
        assert disks.max_file_size(Path()) == limit, fstype


def test_the_real_drive_is_recognised(tmp_path: Path) -> None:
    """Linux reads /proc/self/mountinfo, Windows asks the volume (runs on both CI jobs)."""
    assert disks.filesystem_type(tmp_path)
    assert disks.max_file_size(tmp_path) is None  # no CI or dev machine runs tests on FAT
    assert disks.free_bytes(tmp_path) > 0


@pytest.mark.linux
def test_space_is_really_reserved(tmp_path: Path) -> None:
    path = tmp_path / "x.part"
    with path.open("wb") as f:
        assert disks.reserve(f.fileno(), 8 * 1024 * 1024)
    stat = path.stat()
    assert stat.st_size == 8 * 1024 * 1024
    assert stat.st_blocks * 512 >= 8 * 1024 * 1024  # allocated, not sparse


def failing_fallocate(code: int):
    def fallocate(fd: int, mode: int, offset: int, length: int) -> int:
        ctypes.set_errno(code)
        return -1

    return fallocate


def test_a_filesystem_that_cant_reserve_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(disks, "_fallocate", lambda: failing_fallocate(errno.EOPNOTSUPP))
    with (tmp_path / "x").open("wb") as f:
        assert disks.reserve(f.fileno(), 1024) is False


def test_a_full_drive_is_reported_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(disks, "_fallocate", lambda: failing_fallocate(errno.ENOSPC))
    with (tmp_path / "x").open("wb") as f, pytest.raises(OSError) as info:
        disks.reserve(f.fileno(), 1024)
    assert info.value.errno == errno.ENOSPC


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="the fallback for other OSes")
def test_elsewhere_nothing_is_reserved(tmp_path: Path) -> None:
    with (tmp_path / "x").open("wb") as f:
        assert disks.reserve(f.fileno(), 1024) is False
    assert Path(tmp_path / "x").stat().st_size == 0
