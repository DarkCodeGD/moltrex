// SPDX-License-Identifier: GPL-3.0-or-later
// One option on the Settings page (D46): what it is, a sentence on what it does, its control,
// and a ↺ that puts the default back (there only when the option differs from it). A value
// the core refused shows in red under the words. In a narrow page the control goes under the
// words instead of beside them.
import QtQuick
import MoltrexTheme

Item {
    id: row

    property string label: ""
    property string help: ""
    property string problem: ""
    property bool changed: false
    /// The control takes the full width under the words (a long list of extensions).
    property bool block: false
    readonly property bool stacked: block || width < 560
    default property alias content: slot.data
    signal reset()

    implicitHeight: 32 + (stacked ? words.implicitHeight + 10 + slot.height
                                  : Math.max(words.implicitHeight, slot.height))

    Column {
        id: words
        // Beside a taller control, a short label sits on its middle line.
        y: 16 + (row.stacked ? 0 : Math.max(0, (slot.height - implicitHeight) / 2))
        width: row.stacked ? row.width - resetButton.width - 8
                           : row.width - slot.width - resetButton.width - 32
        spacing: 4
        Text {
            width: parent.width
            wrapMode: Text.Wrap
            text: row.label
            color: Theme.color.text
            font.family: Theme.fontBody
            font.pixelSize: 13
            font.weight: Font.Medium
        }
        Text {
            width: parent.width
            visible: text !== ""
            wrapMode: Text.Wrap
            text: row.help
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
            lineHeight: 1.15
        }
        Text {
            objectName: "settingProblem"
            width: parent.width
            visible: text !== ""
            wrapMode: Text.Wrap
            text: row.problem
            color: Theme.color.crimson
            font.family: Theme.fontBody
            font.pixelSize: 12
        }
    }

    Item {
        id: slot
        width: childrenRect.width
        height: childrenRect.height
        x: row.stacked ? 0 : row.width - width - resetButton.width - 8
        y: row.stacked ? words.y + words.implicitHeight + 10
                       : 16 + Math.max(0, (Math.min(words.implicitHeight, 44) - height) / 2)
    }

    Button {
        id: resetButton
        objectName: "resetSetting"
        anchors.right: parent.right
        y: slot.y + (slot.height - height) / 2
        small: true
        square: true
        variant: "ghost"
        iconName: "retry"
        text: qsTr("Put back the default")
        enabled: row.changed
        opacity: row.changed ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: Theme.fast } }
        onClicked: row.reset()
    }

    Rectangle {
        anchors.bottom: parent.bottom
        width: parent.width
        height: 1
        color: Theme.color.border
    }
}
