// SPDX-License-Identifier: GPL-3.0-or-later
// A one-line text field, optionally with a leading icon (the search field is one of these).
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.TextField {
    id: control

    property string iconName: ""

    implicitHeight: 40
    implicitWidth: 240
    leftPadding: iconName !== "" ? 36 : 12
    rightPadding: 12
    verticalAlignment: TextInput.AlignVCenter
    color: Theme.color.text
    placeholderTextColor: Theme.color.text2
    selectionColor: Theme.color.accent
    selectedTextColor: Theme.color.onAccent
    font.family: Theme.fontBody
    font.pixelSize: 13
    hoverEnabled: true
    Accessible.name: placeholderText

    background: Rectangle {
        radius: 8
        color: Theme.color.bg
        border.width: 1
        border.color: control.activeFocus ? Theme.color.accentText
            : control.hovered ? Theme.color.text2 : Theme.color.border
        Behavior on border.color { ColorAnimation { duration: Theme.fast } }

        Icon {
            x: 12
            anchors.verticalCenter: parent.verticalCenter
            name: control.iconName
            color: Theme.color.text2
        }
    }

    // The placeholder, drawn like the mockup: secondary text where the typing will go.
    Text {
        x: control.leftPadding
        anchors.verticalCenter: parent.verticalCenter
        visible: control.text === "" && !control.preeditText
        text: control.placeholderText
        color: control.placeholderTextColor
        font: control.font
    }
}
