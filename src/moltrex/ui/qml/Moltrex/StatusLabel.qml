// SPDX-License-Identifier: GPL-3.0-or-later
// A download's state as a word and an icon, never colour alone (docs/DESIGN.md, rule 2).
import QtQuick
import MoltrexTheme

Row {
    id: label

    property string kind: "queued"
    property string text: ""

    readonly property color tint: kind === "active" ? Theme.color.accentText
        : kind === "done" ? Theme.color.gold
        : kind === "failed" ? Theme.color.crimson
        : Theme.color.text2

    spacing: 6
    Accessible.role: Accessible.StaticText
    Accessible.name: text

    Icon {
        anchors.verticalCenter: parent.verticalCenter
        size: 14
        color: label.tint
        name: label.kind === "active" ? "download"
            : label.kind === "paused" ? "pause"
            : label.kind === "done" ? "check"
            : label.kind === "failed" ? "warning"
            : "clock"
    }
    Text {
        anchors.verticalCenter: parent.verticalCenter
        text: label.text
        color: label.tint
        font.family: Theme.fontBody
        font.pixelSize: 12
        font.weight: Font.Medium
        Behavior on color { ColorAnimation { duration: Theme.med } }
    }
}
