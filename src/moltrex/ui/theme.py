# SPDX-License-Identifier: GPL-3.0-or-later
"""The look as data: colour tokens for both themes and the motion tokens (D41, docs/DESIGN.md).

QML reads it as the `Theme` singleton (`import MoltrexTheme`): `Theme.color.bg`, `Theme.med`,
`Theme.animate`. The tokens live here rather than in QML so tests can check promises the design
makes, such as every text colour meeting WCAG AA on the surfaces it's drawn on.

Dark or light follows the desktop (Qt's `colorScheme`, which tracks Plasma's and GNOME's
setting live) unless `mode` says otherwise. Every engine gets its own Theme (a QML singleton
per engine), and `window.py` sets the motion scale read from the desktop (platform/motion.py).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QmlElement, QmlSingleton

QML_IMPORT_NAME = "MoltrexTheme"
QML_IMPORT_MAJOR_VERSION = 1

#: Obsidian & Ember: the default.
DARK: Final[dict[str, str]] = {
    "bg": "#120C0A",
    "surface": "#1A120F",
    "surface2": "#241915",
    "raised": "#2E211B",
    "border": "#3A2A22",
    "text": "#EDE0CF",
    "text2": "#A99A8F",
    "accent": "#F26B1D",
    "accentText": "#FF8A3D",
    "onAccent": "#1A0D06",
    "molten": "#FFB347",
    "emberDeep": "#B8400E",
    "cooled": "#6E3529",
    "gold": "#D9B26A",
    "goldFill": "#A8843F",
    "crimson": "#F0545C",
    "wine": "#2C0D12",
    "wineBorder": "#5E1A25",
    "track": "#2B1F1A",
    "sel": "#2A1B15",
}

#: Ash: neutral greys; only the ember is warm (a warm grey read as brown and was rejected).
LIGHT: Final[dict[str, str]] = {
    "bg": "#F3F3F5",
    "surface": "#FFFFFF",
    "surface2": "#ECECEF",
    "raised": "#FFFFFF",
    "border": "#D9D9DE",
    "text": "#1B1B1F",
    "text2": "#5C5C66",
    "accent": "#C2410C",
    "accentText": "#B23A0A",
    "onAccent": "#FFFFFF",
    "molten": "#FF9A3C",
    "emberDeep": "#A8360A",
    "cooled": "#A9A9B3",
    "gold": "#8F6A00",
    "goldFill": "#D9A82E",
    "crimson": "#C42032",
    "wine": "#FDEEEE",
    "wineBorder": "#F3C4C6",
    "track": "#E3E3E8",
    "sel": "#FDEDE3",
}

#: Motion tokens in milliseconds at normal speed (docs/DESIGN.md, "Motion").
FAST, MED, SLOW = 120, 220, 320
FLOW = 3000  # one cycle of the molten flow

MODES: Final = ("system", "dark", "light")

#: Type (docs/DESIGN.md, "Type"). Until the fonts are bundled, Qt falls back to the system sans.
FONT_BODY: Final = "Inter"
FONT_DISPLAY: Final = "Space Grotesk"


@QmlElement
@QmlSingleton
class Theme(QObject):
    changed = Signal()
    motionChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mode = "system"
        self._scale = 1.0
        hints = QGuiApplication.styleHints()
        self._system = hints.colorScheme()
        hints.colorSchemeChanged.connect(self.on_system_scheme)

    @Slot(Qt.ColorScheme)
    def on_system_scheme(self, scheme: Qt.ColorScheme) -> None:
        """The desktop switched light/dark (Qt's `colorSchemeChanged`)."""
        if scheme == self._system:
            return
        self._system = scheme
        if self._mode == "system":
            self.changed.emit()

    # --- dark or light ---------------------------------------------------------------------

    def _get_mode(self) -> str:
        return self._mode

    def _set_mode(self, mode: str) -> None:
        if mode not in MODES or mode == self._mode:
            return
        self._mode = mode
        self.changed.emit()  # mode, dark and color all notify through this one signal

    def _is_dark(self) -> bool:
        if self._mode != "system":
            return self._mode == "dark"
        # Unknown (no desktop preference, e.g. a bare X session) means our default: dark.
        return self._system is not Qt.ColorScheme.Light

    def _palette(self) -> dict[str, str]:
        return dict(DARK if self._is_dark() else LIGHT)

    mode = Property(str, _get_mode, _set_mode, notify=changed)
    dark = Property(bool, _is_dark, notify=changed)
    color = Property(dict, _palette, notify=changed)  # a QVariantMap in QML

    def _font_body(self) -> str:
        return FONT_BODY

    def _font_display(self) -> str:
        return FONT_DISPLAY

    fontBody = Property(str, _font_body, constant=True)
    fontDisplay = Property(str, _font_display, constant=True)

    # --- motion ----------------------------------------------------------------------------

    def _get_scale(self) -> float:
        return self._scale

    def _set_scale(self, scale: float) -> None:
        scale = max(0.0, scale)
        if scale == self._scale:
            return
        self._scale = scale
        self.motionChanged.emit()

    def set_motion_scale(self, scale: float) -> None:
        """The desktop's animation speed factor (platform/motion.py): 0 turns motion off."""
        self._set_scale(scale)

    def _ms(self, base: int) -> int:
        return round(base * self._scale)

    def _fast(self) -> int:
        return self._ms(FAST)

    def _med(self) -> int:
        return self._ms(MED)

    def _slow(self) -> int:
        return self._ms(SLOW)

    def _flow(self) -> int:
        return self._ms(FLOW)

    def _animate(self) -> bool:
        return self._scale > 0

    motionScale = Property(float, _get_scale, _set_scale, notify=motionChanged)
    fast = Property(int, _fast, notify=motionChanged)
    med = Property(int, _med, notify=motionChanged)
    slow = Property(int, _slow, notify=motionChanged)
    flow = Property(int, _flow, notify=motionChanged)
    animate = Property(bool, _animate, notify=motionChanged)
