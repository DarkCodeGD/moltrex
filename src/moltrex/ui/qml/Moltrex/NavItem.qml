// SPDX-License-Identifier: GPL-3.0-or-later
// One entry in the sidebar: a label and its count; ember when it's the current filter.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.ItemDelegate {
    id: control

    property int count: 0
    property bool showCount: true  // the Settings page's sections have no count
    property bool current: false

    implicitHeight: 38
    implicitWidth: 200
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    leftPadding: 10
    rightPadding: 10
    Accessible.role: Accessible.RadioButton
    Accessible.checked: current
    Accessible.name: showCount ? text + ", " + count : text

    background: Rectangle {
        radius: 8
        color: control.current ? Theme.color.sel
            : control.hovered ? Theme.color.surface2 : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.fast } }
        FocusRing { visible: control.visualFocus; radius: 10 }
    }

    contentItem: Item {
        implicitHeight: 20
        Text {
            anchors.left: parent.left
            anchors.right: countLabel.left
            anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            text: control.text
            elide: Text.ElideRight
            color: control.current ? Theme.color.accentText : Theme.color.text
            font.family: Theme.fontBody
            font.pixelSize: 13
            font.weight: control.current ? Font.DemiBold : Font.Normal
            Behavior on color { ColorAnimation { duration: Theme.fast } }
        }
        Text {
            id: countLabel
            visible: control.showCount
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: control.count
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
            font.weight: Font.Medium
            font.features: { "tnum": 1 }
        }
    }
}
