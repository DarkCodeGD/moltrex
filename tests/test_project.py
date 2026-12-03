# SPDX-License-Identifier: GPL-3.0-or-later
"""Project-wide guards: the package runs, and every source file carries its license header."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import moltrex
from moltrex.__main__ import main
from tests import launch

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


def test_python_m_moltrex_runs() -> None:
    """The package starts as a program on every OS (and `--version` never needs Qt)."""
    result = subprocess.run(
        [sys.executable, "-m", "moltrex", "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Moltrex" in result.stdout


@pytest.mark.linux  # Windows has no SIGTERM to send: terminate() there is a hard kill
def test_the_app_shows_its_window_and_closes_cleanly_when_asked() -> None:
    stopped = launch.stop(launch.start())
    assert stopped.returncode == 0, stopped.stderr
    assert "Got SIGTERM: closing." in stopped.log
    assert stopped.log.rstrip().endswith("Moltrex stopped.")


def test_every_python_file_has_an_spdx_header() -> None:
    """D14: GPL-3.0-or-later SPDX header on the first line of every source and test file."""
    files = [*REPO.joinpath("src").rglob("*.py"), *REPO.joinpath("tests").rglob("*.py")]
    missing = [
        str(f.relative_to(REPO))
        for f in files
        if not f.read_text(encoding="utf-8").startswith(SPDX)
    ]
    assert not missing, f"missing SPDX header: {missing}"


def test_every_extension_file_has_an_spdx_header() -> None:
    """D14 for the extension's TypeScript and build scripts (node_modules and builds aside)."""
    folders = ("src", "test", "scripts")
    files = [
        f
        for folder in folders
        for pattern in ("*.ts", "*.mjs")
        for f in REPO.joinpath("extension", folder).rglob(pattern)
    ]
    assert len(files) >= 6, "the extension's sources moved: update this test"
    missing = [
        str(f.relative_to(REPO))
        for f in files
        if not f.read_text(encoding="utf-8").startswith(SPDX.replace("#", "//", 1))
    ]
    assert not missing, f"missing SPDX header: {missing}"


def _unencoded_text_io(source: str) -> list[int]:
    """Line numbers of text-mode file I/O calls that don't pass encoding= (AST-based, so
    multi-line calls and binary modes are handled correctly)."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or any(k.arg == "encoding" for k in node.keywords):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in {"read_text", "write_text"}:
            lines.append(node.lineno)
        elif name in {"open", "fdopen"}:
            owner = getattr(func, "value", None)
            owner_name = getattr(owner, "id", "")
            if name == "open" and owner_name == "os":
                continue  # os.open() is a raw fd: no text mode, no encoding
            if owner_name[:1].isupper():
                continue  # SomeClass.open(...) is a constructor-style classmethod, not file I/O
            # mode = first positional arg for Path.open(), second for open()/fdopen()
            pos = 0 if isinstance(func, ast.Attribute) and name == "open" else 1
            mode_nodes = [k.value for k in node.keywords if k.arg == "mode"]
            if len(node.args) > pos:
                mode_nodes.append(node.args[pos])
            # every string the mode could be ("r+b" if x else "wb" counts as binary)
            modes = [
                c.value
                for m in mode_nodes[:1]
                for c in ast.walk(m)
                if isinstance(c, ast.Constant) and isinstance(c.value, str)
            ] or ["r"]
            if not all("b" in m for m in modes):
                lines.append(node.lineno)
    return sorted(lines)


def test_guard_catches_what_it_should() -> None:
    bad = (
        "p.read_text()\nopen(f)\nPath(x).open('w')\nos.fdopen(fd, 'w')\n"
        "p.open('rb' if a else 'w')\n"
    )
    good = (
        "p.read_text(encoding='utf-8')\np.write_text(\n  'x',\n  encoding='utf-8',\n)\n"
        "open(f, 'rb')\nPath(x).open('r+b')\nos.open(p, 0)\nos.fdopen(fd, 'w', encoding='utf-8')\n"
        "p.open('r+b' if a else 'wb')\nStore.open(db_path)\n"
    )
    assert _unencoded_text_io(bad) == [1, 2, 3, 4, 5]
    assert _unencoded_text_io(good) == []


def test_text_file_io_always_names_an_encoding() -> None:
    """Windows reads text as cp1252 unless told otherwise (that broke CI once). Ruff's PLW1514
    can't see through untyped variables, so this AST scan is the backstop."""
    offenders = [
        f"{f.relative_to(REPO)}:{n}"
        for f in [*REPO.joinpath("src").rglob("*.py"), *REPO.joinpath("tests").rglob("*.py")]
        for n in _unencoded_text_io(f.read_text(encoding="utf-8"))
    ]
    assert not offenders, f"text I/O without encoding=: {offenders}"
