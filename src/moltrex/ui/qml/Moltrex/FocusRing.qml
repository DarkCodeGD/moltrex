// SPDX-License-Identifier: GPL-3.0-or-later
// The keyboard focus ring: 2 px of ember, 2 px outside the control (docs/DESIGN.md).
import QtQuick
import MoltrexTheme

Rectangle {
    anchors.fill: parent
    anchors.margins: -4
    radius: 12
    color: "transparent"
    border.width: 2
    border.color: Theme.color.accentText
}
