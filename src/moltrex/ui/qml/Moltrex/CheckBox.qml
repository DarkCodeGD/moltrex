// SPDX-License-Identifier: GPL-3.0-or-later
// A yes/no choice with its sentence beside it. Checked is ember, the tick draws itself in.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.CheckBox {
    id: control

    implicitHeight: Math.max(28, label.implicitHeight)
    implicitWidth: 20 + spacing + label.implicitWidth
    spacing: 10
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: text

    indicator: Rectangle {
        width: 20
        height: 20
        anchors.verticalCenter: parent.verticalCenter
        radius: 5
        color: control.checked ? Theme.color.accent : Theme.color.bg
        border.width: 1
        border.color: control.checked ? Theme.color.accent
            : control.hovered ? Theme.color.text2 : Theme.color.border
        Behavior on color { ColorAnimation { duration: Theme.fast } }
        Behavior on border.color { ColorAnimation { duration: Theme.fast } }

        Icon {
            anchors.centerIn: parent
            name: "check"
            size: 14
            color: Theme.color.onAccent
            opacity: control.checked ? 1 : 0
            scale: control.checked ? 1 : 0.6
            Behavior on opacity { NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic } }
            Behavior on scale { NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic } }
        }
        FocusRing { visible: control.visualFocus; radius: 8 }
    }

    contentItem: Text {
        id: label
        leftPadding: 20 + control.spacing
        text: control.text
        wrapMode: Text.Wrap
        verticalAlignment: Text.AlignVCenter
        color: Theme.color.text
        font.family: Theme.fontBody
        font.pixelSize: 13
    }
}
