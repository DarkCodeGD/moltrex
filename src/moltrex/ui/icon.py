# SPDX-License-Identifier: GPL-3.0-or-later
"""Moltrex's icon (D47): which drawing serves which size, and how it's turned into pixels.

Two SVGs in qml/Moltrex/images draw the same mark: `moltrex-small.svg`, bolder, for 16-32 px,
and `moltrex.svg`, detailed, above that. The window icon uses both, and so does the hicolor
tree that scripts/render_icons.py builds for packaging.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

IMAGES_DIR = Path(__file__).parent / "qml" / "Moltrex" / "images"

#: Up to this size the bolder small mark is used; the detailed one falls apart below it.
SMALL_UP_TO = 32

#: The sizes a desktop asks for most (taskbar, task switcher, menus, About).
WINDOW_SIZES = (16, 22, 24, 32, 48, 64, 128, 256)


def source_for(size: int) -> Path:
    """The SVG drawn for `size` pixels."""
    return IMAGES_DIR / ("moltrex-small.svg" if size <= SMALL_UP_TO else "moltrex.svg")


def render(svg: Path, size: int) -> QImage:
    """`svg` as a transparent `size` by `size` image."""
    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise ValueError(f"not a valid SVG: {svg}")
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def app_icon() -> QIcon:
    """One picture per size, each from the drawing made for it. (An SVG QIcon would keep only
    one file and scale it, so 16 px would get the detailed mark.) An installed Moltrex is also
    found by name through its desktop file; this covers a run from source."""
    icon = QIcon()
    for size in WINDOW_SIZES:
        icon.addPixmap(QPixmap.fromImage(render(source_for(size), size)))
    return icon
