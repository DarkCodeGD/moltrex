// SPDX-License-Identifier: GPL-3.0-or-later
// The little file-type tag at the start of a row: "ISO", "PDF", "APP".
import QtQuick
import MoltrexTheme

Rectangle {
    property alias text: label.text

    implicitWidth: 32
    implicitHeight: 32
    radius: 8
    color: Theme.color.surface2
    border.color: Theme.color.border

    Text {
        id: label
        anchors.centerIn: parent
        color: Theme.color.text2
        font.family: Theme.fontDisplay
        font.pixelSize: 9
        font.weight: Font.DemiBold
        font.letterSpacing: 0.4
    }
}
