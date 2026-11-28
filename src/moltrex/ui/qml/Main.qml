// SPDX-License-Identifier: GPL-3.0-or-later
// The window. QML only draws: every number, word and action comes from Python (D40).
import QtQuick
import QtQuick.Controls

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

    ListView {
        id: list
        objectName: "jobList"
        anchors.fill: parent
        model: root.jobs
        delegate: Label {
            required property string name
            required property string statusText
            text: name + " · " + statusText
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
