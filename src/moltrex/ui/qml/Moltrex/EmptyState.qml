// SPDX-License-Identifier: GPL-3.0-or-later
// What an empty place says, calmly, with the one thing to do about it (if any).
import QtQuick
import MoltrexTheme

Column {
    id: empty

    property string iconName: "download"
    property string title: ""
    property string body: ""
    property string actionText: ""
    signal action()

    spacing: 10

    Icon {
        anchors.horizontalCenter: parent.horizontalCenter
        name: empty.iconName
        size: 28
        color: Theme.color.text2
    }
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        text: empty.title
        color: Theme.color.text
        font.family: Theme.fontDisplay
        font.pixelSize: 16
        font.weight: Font.DemiBold
    }
    Text {
        width: Math.min(implicitWidth, 360)
        anchors.horizontalCenter: parent.horizontalCenter
        visible: empty.body !== ""
        text: empty.body
        wrapMode: Text.Wrap
        horizontalAlignment: Text.AlignHCenter
        color: Theme.color.text2
        font.family: Theme.fontBody
        font.pixelSize: 13
    }
    Button {
        anchors.horizontalCenter: parent.horizontalCenter
        visible: empty.actionText !== ""
        variant: "primary"
        iconName: "add"
        text: empty.actionText
        onClicked: empty.action()
    }
}
