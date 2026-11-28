// SPDX-License-Identifier: GPL-3.0-or-later
// A small tooltip in the app's own look.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.ToolTip {
    id: tip
    delay: 500
    timeout: 6000
    margins: 8
    padding: 8
    y: -implicitHeight - 6
    x: (parent ? (parent.width - implicitWidth) / 2 : 0)
    implicitWidth: label.implicitWidth + 2 * padding
    implicitHeight: label.implicitHeight + 2 * padding

    contentItem: Text {
        id: label
        text: tip.text
        color: Theme.color.text
        font.family: Theme.fontBody
        font.pixelSize: 12
    }
    background: Rectangle {
        radius: 8
        color: Theme.color.raised
        border.color: Theme.color.border
    }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast } }
    exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: Theme.fast } }
}
