# SPDX-License-Identifier: GPL-3.0-or-later
"""Every folder Moltrex can write to resolves inside the test's temp dir, on every OS.

This guard exists because on Windows platformdirs ignored the fake %APPDATA% and tests wrote to
the real profile, and nothing noticed until a test collided with a leftover file.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from moltrex.platform import paths

DIRS = ["config_dir", "data_dir", "log_dir", "downloads_dir"]


@pytest.mark.parametrize("name", DIRS)
def test_folder_is_inside_the_fake_home(name: str, isolated_home: Path) -> None:
    resolved = getattr(paths, name)().resolve()
    assert resolved.is_relative_to(isolated_home.resolve()), f"{name} -> {resolved}"


def test_subprocesses_see_the_same_fake_folders(isolated_home: Path) -> None:
    code = "from moltrex.platform import paths; " + "; ".join(
        f"print(paths.{name}())" for name in DIRS
    )
    out = subprocess.run(  # noqa: S603 - our own interpreter running a literal snippet
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=True
    ).stdout.split()
    assert len(out) == len(DIRS)
    for line in out:
        assert Path(line).resolve().is_relative_to(isolated_home.resolve()), line
