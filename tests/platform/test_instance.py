# SPDX-License-Identifier: GPL-3.0-or-later
"""One Moltrex per session (D35). Portable: Windows CI runs the msvcrt path."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from moltrex.platform import instance


def test_only_one_holder_at_a_time(tmp_path: Path) -> None:
    first = instance.acquire(tmp_path / "run")
    assert first is not None and first.held
    assert instance.acquire(tmp_path / "run") is None  # a second launch
    first.release()
    assert not first.held
    again = instance.acquire(tmp_path / "run")
    assert again is not None
    again.release()
    first.release()  # releasing twice is harmless


def test_another_process_sees_the_lock_and_a_dead_one_leaves_none(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    code = (
        "import sys; from pathlib import Path; from moltrex.platform import instance; "
        "print(instance.acquire(Path(sys.argv[1])) is not None)"
    )
    held = instance.acquire(folder)
    assert held is not None
    try:
        out = subprocess.run(  # noqa: S603 - our own interpreter running a literal snippet
            [sys.executable, "-c", code, str(folder)], capture_output=True, text=True,
            timeout=30, check=True,
        ).stdout.strip()  # fmt: skip
        assert out == "False"
    finally:
        held.release()
    # the child exited holding nothing; and a process that dies holding the lock frees it:
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code, str(folder)], capture_output=True, text=True,
        timeout=30, check=True,
    ).stdout.strip()  # fmt: skip
    assert out == "True"
    assert instance.acquire(folder) is not None


@pytest.mark.linux
def test_the_folder_is_private(tmp_path: Path) -> None:
    lock = instance.acquire(tmp_path / "run")
    assert lock is not None
    try:
        assert (tmp_path / "run").stat().st_mode & 0o777 == 0o700
        assert lock.path.stat().st_mode & 0o777 == 0o600
    finally:
        lock.release()
