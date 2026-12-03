// SPDX-License-Identifier: GPL-3.0-or-later
// Moltrex's icon (D47, the small mark drawn for this size) and its name, in the top bar.
import QtQuick
import MoltrexTheme

Row {
    spacing: 9

    Image {
        objectName: "logoMark"
        width: 26
        height: 26
        anchors.verticalCenter: parent.verticalCenter
        source: Qt.resolvedUrl("images/moltrex-small.svg")
        sourceSize: Qt.size(width, height)  // drawn at this size (times the screen's scale)
        smooth: true
        Accessible.ignored: true  // the name beside it says it
    }
    Text {
        anchors.verticalCenter: parent.verticalCenter
        text: qsTr("Moltrex")
        color: Theme.color.text
        font.family: Theme.fontDisplay
        font.pixelSize: 19
        font.weight: Font.DemiBold
        font.letterSpacing: -0.2
    }
}
