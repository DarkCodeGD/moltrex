# SPDX-License-Identifier: GPL-3.0-or-later
"""Project-wide guards: the package runs, and every source file carries its license header."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import moltrex
from moltrex.__main__ import main

REPO = Path(__file__).resolve().parent.parent
SPDX = "# SPDX-License-Identifier: GPL-3.0-or-later"


def test_version_matches_package_metadata() -> None:
    assert moltrex.__version__ == "0.0.1"


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    try:
        main(["--version"])
    except SystemExit as exc:  # argparse exits after printing the version
        assert exc.code == 0
    assert "Moltrex 0.0.1" in capsys.readouterr().out


def test_python_m_moltrex_starts_and_exits_cleanly() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "moltrex"], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr


def test_every_python_file_has_an_spdx_header() -> None:
    """D14: GPL-3.0-or-later SPDX header on the first line of every source and test file."""
    files = [*REPO.joinpath("src").rglob("*.py"), *REPO.joinpath("tests").rglob("*.py")]
    missing = [str(f.relative_to(REPO)) for f in files if not f.read_text().startswith(SPDX)]
    assert not missing, f"missing SPDX header: {missing}"
