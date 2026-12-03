# SPDX-License-Identifier: GPL-3.0-or-later
"""Collect every translatable string into translations/moltrex.ts, and build translations (D54).

The strings come from three places, all read by Qt's own `lupdate`:

* QML: `qsTr("...")`, in the context of the file's name ("AddDialog")
* the UI's Python: `translate("Context", "...")` (moltrex.ui.words)
* the core: `QT_TRANSLATE_NOOP("Core", "...")` (moltrex.core.words), shown by the UI with `say()`

`translations/moltrex.ts` is the template: every English source text, none translated, and no
line numbers, so it changes only when a string does. A test fails when it's out of date, so a
new string can't slip past translators. A language is `translations/moltrex_<code>.ts` (a copy of
the template that a translator filled in, or one Weblate made), built into
`src/moltrex/ui/i18n/moltrex_<code>.qm`, which Moltrex loads for the desktop's language.

    uv run python scripts/translations.py            # refresh the template (and the languages)
    uv run python scripts/translations.py --check    # exit 1 if the template is out of date
    uv run python scripts/translations.py --release  # build the .qm files
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "moltrex"
TRANSLATIONS = ROOT / "translations"
TEMPLATE = TRANSLATIONS / "moltrex.ts"
COMPILED = PACKAGE / "ui" / "i18n"


def sources() -> list[Path]:
    """Every file people's words can come from: the core, the UI's Python and its QML."""
    found = [
        *(PACKAGE / "core").glob("*.py"),
        *(PACKAGE / "ui").glob("*.py"),
        *(PACKAGE / "ui" / "qml").rglob("*.qml"),
    ]
    return sorted(found)


def languages() -> list[Path]:
    return sorted(TRANSLATIONS.glob("moltrex_*.ts"))


def tool(name: str) -> Path:
    """PySide6's wrapper for a Qt tool ("lupdate", "lrelease"), from this environment."""
    for folder in (Path(sysconfig.get_path("scripts")), Path(sys.executable).parent):
        for candidate in (folder / f"pyside6-{name}", folder / f"pyside6-{name}.exe"):
            if candidate.exists():
                return candidate
    found = shutil.which(f"pyside6-{name}")
    if found is None:
        raise FileNotFoundError(f"pyside6-{name} isn't installed (uv sync installs it)")
    return Path(found)


def _run(command: list[str]) -> None:
    subprocess.run(command, cwd=ROOT, check=True)  # noqa: S603 - our own tool and files


def extract(target: Path) -> None:
    """Write every source string to `target` (a .ts file), keeping translations already in it."""
    files = [str(path.relative_to(ROOT)) for path in sources()]
    lupdate = str(tool("lupdate"))
    _run([lupdate, "-silent", "-locations", "none", "-no-obsolete", *files, "-ts", str(target)])


def is_current() -> bool:
    """Whether the committed template holds exactly the strings in the code today."""
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / TEMPLATE.name
        extract(fresh)
        return TEMPLATE.exists() and _lines(fresh) == _lines(TEMPLATE)


def _lines(path: Path) -> list[str]:
    """The file's lines, whatever line endings a checkout gave it (Windows: CRLF)."""
    return path.read_text(encoding="utf-8").splitlines()


def release(source: Path, target: Path) -> None:
    """Build one .ts into the .qm Moltrex loads."""
    target.parent.mkdir(parents=True, exist_ok=True)
    _run([str(tool("lrelease")), "-silent", str(source), "-qm", str(target)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect and build Moltrex's translations.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="exit 1 if the template is stale")
    group.add_argument("--release", action="store_true", help="build the .qm files")
    args = parser.parse_args(argv)
    if args.check:
        if is_current():
            return 0
        sys.stderr.write("translations/moltrex.ts is out of date: run scripts/translations.py\n")
        return 1
    if args.release:
        for ts in languages():
            release(ts, COMPILED / ts.with_suffix(".qm").name)
        return 0
    TRANSLATIONS.mkdir(exist_ok=True)
    TEMPLATE.unlink(missing_ok=True)  # the template is rebuilt whole: it never holds a translation
    extract(TEMPLATE)
    for ts in languages():
        extract(ts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
