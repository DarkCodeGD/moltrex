// SPDX-License-Identifier: GPL-3.0-or-later
// Why a download stopped, in two parts: what happened, then the button that fixes it
// (docs/DESIGN.md, "Words"). The raw facts wait under "Details".
import QtQuick
import MoltrexTheme

Rectangle {
    id: card

    property string message: ""
    property string action: ""
    property string detail: ""
    property string fixLabel: ""
    property bool fixReady: false
    /// Also "Try again", for when the user has fixed it outside Moltrex (freed space, say).
    property bool retryToo: false
    signal fix()
    signal retry()

    implicitHeight: column.implicitHeight + 28
    radius: 10
    color: Theme.color.wine
    border.color: Theme.color.wineBorder
    Accessible.role: Accessible.AlertMessage
    Accessible.name: message + " " + action

    Column {
        id: column
        x: 16
        y: 14
        width: parent.width - 32
        spacing: 10

        Row {
            width: parent.width
            spacing: 10
            Icon {
                name: "warning"
                color: Theme.color.crimson
                size: 18
            }
            Column {
                width: parent.width - 28
                spacing: 4
                Text {
                    width: parent.width
                    text: card.message
                    wrapMode: Text.Wrap
                    color: Theme.color.text
                    font.family: Theme.fontBody
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
                Text {
                    width: parent.width
                    text: card.action
                    wrapMode: Text.Wrap
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
            }
        }

        Flow {
            width: parent.width
            spacing: 8
            Button {
                objectName: "fixButton"
                visible: card.fixReady
                small: true
                variant: "primary"
                text: card.fixLabel
                onClicked: card.fix()
            }
            Button {
                objectName: "retryTooButton"
                visible: card.retryToo
                small: true
                text: qsTr("Try again")
                onClicked: card.retry()
            }
            Button {
                visible: card.detail !== ""
                small: true
                variant: "ghost"
                text: details.visible ? qsTr("Hide details") : qsTr("Details")
                onClicked: details.visible = !details.visible
            }
        }

        Text {
            id: details
            visible: false
            width: parent.width
            text: card.detail
            wrapMode: Text.WrapAnywhere
            color: Theme.color.text2
            font.family: "monospace"
            font.pixelSize: 11
        }
    }
}
