// SPDX-License-Identifier: GPL-3.0-or-later
// The window. QML only draws: every number, word and action comes from Python (D40).
import QtQuick
import QtQuick.Controls
import MoltrexTheme
import Moltrex

ApplicationWindow {
    id: root

    required property QtObject app
    required property var jobs
    required property var selected

    width: 1280
    height: 800
    minimumWidth: 720
    minimumHeight: 480
    visible: true
    title: "Moltrex"
    color: Theme.color.bg

    // The shared clock ticks only while someone can see it move (docs/DESIGN.md).
    Binding {
        target: Clock
        property: "active"
        value: root.visible && root.visibility !== Window.Minimized && root.app.activeCount > 0
    }

    ListView {
        id: list
        objectName: "jobList"
        anchors.fill: parent
        anchors.margins: 16
        spacing: 12
        model: root.jobs
        delegate: Column {
            id: row
            required property string name
            required property string statusText
            required property string stateKey
            required property real fraction
            width: ListView.view.width
            spacing: 4
            Label {
                text: row.name + " · " + row.statusText
                color: Theme.color.text
            }
            MoltenBar {
                width: parent.width
                value: row.fraction
                kind: row.stateKey
            }
        }
    }

    Connections {
        target: root.app
        function onShowRequested() {
            root.show()
            root.raise()
            root.requestActivate()
        }
    }
}
