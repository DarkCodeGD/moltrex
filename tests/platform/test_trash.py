# SPDX-License-Identifier: GPL-3.0-or-later
"""The system Trash, for real, in the test's throwaway HOME (never the developer's own)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from moltrex.platform.trash import move_to_trash


@pytest.mark.linux
def test_a_file_goes_to_the_trash_where_the_file_manager_can_restore_it(
    isolated_home: Path,
) -> None:
    downloads = isolated_home / "Downloads"
    file = downloads / "My #1 file.iso"
    file.write_bytes(b"iso")
    move_to_trash(file)
    trash = Path(os.environ["XDG_DATA_HOME"]) / "Trash"
    assert not file.exists()
    assert (trash / "files" / file.name).read_bytes() == b"iso"
    info = (trash / "info" / f"{file.name}.trashinfo").read_text(encoding="utf-8")
    assert "Path=" in info and "My%20%231%20file.iso" in info  # the way back, encoded


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(OSError, match=r"didn't take nothing\.bin"):
        move_to_trash(tmp_path / "nothing.bin")
