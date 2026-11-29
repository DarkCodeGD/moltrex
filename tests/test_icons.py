# SPDX-License-Identifier: GPL-3.0-or-later
"""The hicolor icon tree (D47, D48) is built from the package's SVGs by scripts/render_icons.py,
and stays in step with them."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parent.parent
HICOLOR = ROOT / "data" / "icons" / "hicolor"
IMAGES = ROOT / "src" / "moltrex" / "ui" / "qml" / "Moltrex" / "images"
SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)


def render_icons() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "render_icons", ROOT / "scripts" / "render_icons.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def opaque_share(image: QImage) -> float:
    pixels = [
        image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(image.height())
    ]
    return sum(a > 128 for a in pixels) / len(pixels)


@pytest.mark.parametrize("size", SIZES)
def test_every_size_is_there_and_shows_the_mark(qapp: object, size: int) -> None:
    image = QImage(str(HICOLOR / f"{size}x{size}" / "apps" / "moltrex.png"))
    assert (image.width(), image.height()) == (size, size)
    assert 0.25 < opaque_share(image.scaled(16, 16)) < 0.8  # a mark with no tile behind it


@pytest.mark.parametrize(
    ("folder", "name"), [("scalable", "moltrex.svg"), ("symbolic", "moltrex-symbolic.svg")]
)
def test_the_svgs_are_copies_of_the_package_ones(folder: str, name: str) -> None:
    assert (HICOLOR / folder / "apps" / name).read_bytes() == (IMAGES / name).read_bytes()


def test_the_one_colour_mark_takes_the_desktops_colour() -> None:
    svg = (IMAGES / "moltrex-symbolic.svg").read_text(encoding="utf-8")
    assert 'class="ColorScheme-Text"' in svg and "currentColor" in svg
    assert "Gradient" not in svg  # one colour only


def test_the_script_builds_the_same_tree(qapp: object, tmp_path: Path) -> None:
    script = render_icons()
    written = script.build(tmp_path)
    assert sorted(p.relative_to(tmp_path) for p in written) == sorted(
        p.relative_to(HICOLOR) for p in HICOLOR.rglob("*") if p.is_file()
    )
    assert script.source_for(32).name == "moltrex-small.svg"
    assert script.source_for(48).name == "moltrex.svg"
    for size in SIZES:  # same pixels give or take antialiasing between Qt builds
        fresh = QImage(str(tmp_path / f"{size}x{size}" / "apps" / "moltrex.png"))
        kept = QImage(str(HICOLOR / f"{size}x{size}" / "apps" / "moltrex.png"))
        assert abs(opaque_share(fresh.scaled(16, 16)) - opaque_share(kept.scaled(16, 16))) < 0.05
