// SPDX-License-Identifier: GPL-3.0-or-later
// The first-run welcome (D53): where files will go, the one thing to do next, and how else
// links get in. It sits where the empty list is, never as a popup, and goes for good once
// it's hidden or the first download is added.
import QtQuick
import MoltrexTheme

Rectangle {
    id: card

    required property QtObject app
    signal addLink()
    signal changeFolder()

    implicitWidth: 460
    implicitHeight: column.implicitHeight + 48
    radius: 12
    color: Theme.color.surface
    border.color: Theme.color.border
    Behavior on color { ColorAnimation { duration: Theme.med } }

    Button {
        objectName: "welcomeHide"
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 10
        small: true
        variant: "ghost"
        iconName: "cancel"
        text: qsTr("Hide")
        onClicked: card.app.hideWelcome()
    }

    Column {
        id: column
        x: 28
        y: 24
        width: parent.width - 56
        spacing: 14

        Image {
            width: 40
            height: 40
            source: Qt.resolvedUrl("images/moltrex.svg")  // the detailed mark, above 32 px (D48)
            sourceSize: Qt.size(width, height)
            smooth: true
            Accessible.ignored: true
        }
        Text {
            width: parent.width
            text: qsTr("Welcome to Moltrex")
            wrapMode: Text.Wrap
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 20
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "welcomeWhere"
            width: parent.width
            wrapMode: Text.Wrap
            text: card.app.organiseOn
                ? qsTr("Files go to %1, sorted into folders by type: videos into Videos, music "
                       + "into Music, and so on.").arg(card.app.downloadFolderText)
                : qsTr("Files go straight into %1.").arg(card.app.downloadFolderText)
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        Flow {
            width: parent.width
            spacing: 8
            Button {
                objectName: "welcomeAdd"
                variant: "primary"
                iconName: "add"
                text: qsTr("Add link")
                onClicked: card.addLink()
            }
            Button {
                objectName: "welcomeFolder"
                variant: "ghost"
                iconName: "folder"
                text: qsTr("Change folder…")
                onClicked: card.changeFolder()
            }
        }
        Text {
            width: parent.width
            wrapMode: Text.Wrap
            text: qsTr("Tip: copy a link and press Ctrl+V here, or drop one on this window. A download "
                + "picks up where it left off if your connection drops.")
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
        }
    }
}
