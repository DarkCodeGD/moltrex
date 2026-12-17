// SPDX-License-Identifier: GPL-3.0-or-later
// One download in the list. A delegate: only rows on screen exist, so 500 downloads cost the
// same as 20 (docs/DESIGN.md, "Performance rules"). No effects, no timers of its own.
import QtQuick
import MoltrexTheme

Rectangle {
    id: row

    required property int index
    required property string jobId
    required property string name
    required property string badge
    required property string host
    required property string stateKey
    required property string statusText
    required property string sizeText
    required property real fraction
    required property string percentText
    required property string speedText
    required property string etaText

    property bool selected: false
    // The ListView keeps a few rows ready just outside the view; those draw nothing until they
    // scroll in. Cheaper, and it sidesteps a Qt 6.12 software-renderer bug (no GPU, VMs) that
    // draws a Shape lying wholly outside its clip anyway.
    readonly property bool onScreen: !ListView.view
        || (y + height > ListView.view.contentY && y < ListView.view.contentY + ListView.view.height)
    signal picked()
    signal activated()

    width: ListView.view ? ListView.view.width : 800
    implicitHeight: 56
    color: selected ? Theme.color.sel : hover.hovered ? Qt.alpha(Theme.color.surface2, 0.6) : "transparent"
    Behavior on color { ColorAnimation { duration: Theme.fast } }

    Accessible.role: Accessible.ListItem
    Accessible.name: name + ", " + statusText + (percentText ? ", " + percentText : "")
    Accessible.selected: selected

    HoverHandler { id: hover }
    TapHandler {
        onTapped: row.picked()
        onDoubleTapped: row.activated()
    }

    Rectangle {  // the divider
        anchors.bottom: parent.bottom
        width: parent.width
        height: 1
        color: Theme.color.border
    }

    Row {
        visible: row.onScreen
        x: ListColumns.padding
        height: parent.height
        spacing: ListColumns.gap

        // Name: the type badge, the name, where it comes from.
        Row {
            width: ListColumns.name(row.width)
            anchors.verticalCenter: parent.verticalCenter
            spacing: 10
            TypeBadge { anchors.verticalCenter: parent.verticalCenter; text: row.badge }
            Column {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - 42
                Text {
                    width: parent.width
                    text: row.name
                    elide: Text.ElideMiddle  // keeps the extension visible: "Fedora-K…x86_64.iso"
                    color: Theme.color.text
                    font.family: Theme.fontBody
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
                Text {
                    width: parent.width
                    text: row.host
                    elide: Text.ElideRight
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
            }
        }

        Text {
            width: ListColumns.size
            anchors.verticalCenter: parent.verticalCenter
            horizontalAlignment: Text.AlignRight
            text: row.sizeText
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
            font.features: { "tnum": 1 }
        }

        Row {
            width: ListColumns.progress(row.width)
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            MoltenBar {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - 42
                value: row.fraction
                kind: row.stateKey
            }
            Text {
                width: 34
                anchors.verticalCenter: parent.verticalCenter
                horizontalAlignment: Text.AlignRight
                text: row.percentText
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
                font.features: { "tnum": 1 }
            }
        }

        Text {
            width: ListColumns.speed
            anchors.verticalCenter: parent.verticalCenter
            horizontalAlignment: Text.AlignRight
            text: row.speedText
            color: Theme.color.text
            font.family: Theme.fontBody
            font.pixelSize: 12
            font.features: { "tnum": 1 }
        }

        Text {
            width: ListColumns.left
            anchors.verticalCenter: parent.verticalCenter
            horizontalAlignment: Text.AlignRight
            text: row.etaText
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
            font.features: { "tnum": 1 }
        }

        StatusLabel {
            width: ListColumns.status
            maxWidth: width
            anchors.verticalCenter: parent.verticalCenter
            kind: row.stateKey
            text: row.statusText
        }
    }
}
