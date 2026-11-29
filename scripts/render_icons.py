# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the hicolor icon tree (data/icons/hicolor) from the SVGs in the package (D47, D48).

The SVGs in src/moltrex/ui/qml/Moltrex/images are the only source: the app reads them for its
window, tray and header, and packaging installs what this writes. Which drawing serves
which size comes from moltrex.ui.icon, the same rule the window icon follows.
Run it after changing an icon SVG:

    uv run python scripts/render_icons.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from moltrex.ui.icon import IMAGES_DIR, render, source_for

ROOT = Path(__file__).resolve().parent.parent
HICOLOR = ROOT / "data" / "icons" / "hicolor"

#: The window's sizes plus 512 for software centres.
SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)


def build(out: Path = HICOLOR) -> list[Path]:
    """Write every PNG size plus the scalable and symbolic SVGs; returns the files written."""
    written: list[Path] = []
    for size in SIZES:
        target = out / f"{size}x{size}" / "apps" / "moltrex.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not render(source_for(size), size).save(str(target)):
            raise OSError(f"couldn't write {target}")
        written.append(target)
    for folder, name in (("scalable", "moltrex.svg"), ("symbolic", "moltrex-symbolic.svg")):
        target = out / folder / "apps" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(IMAGES_DIR / name, target)
        written.append(target)
    return written


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    for path in build():
        sys.stdout.write(f"{path.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
