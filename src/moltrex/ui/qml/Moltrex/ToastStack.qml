// SPDX-License-Identifier: GPL-3.0-or-later
// Toasts slide up from the bottom right and leave on their own (docs/DESIGN.md, "Motion").
// A finished download gets Open / Open folder; a refused command gets the core's own sentence.
import QtQuick
import MoltrexTheme

Item {
    id: stack

    readonly property int maxToasts: 3

    function notice(text) {
        add({ kind: "notice", title: text, fileUrl: "", folderUrl: "" })
    }
    function finished(name, fileUrl, folderUrl) {
        add({ kind: "done", title: qsTr("%1 finished").arg(name), fileUrl: fileUrl, folderUrl: folderUrl })
    }
    function add(toast) {
        toasts.insert(0, toast)
        while (toasts.count > maxToasts)
            toasts.remove(toasts.count - 1)
    }

    ListModel { id: toasts }

    ListView {
        objectName: "toasts"
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        width: stack.width
        height: contentHeight
        spacing: 10
        verticalLayoutDirection: ListView.BottomToTop
        interactive: false
        model: toasts

        add: Transition {
            ParallelAnimation {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.slow; easing.type: Easing.OutCubic }
                NumberAnimation { property: "y"; from: stack.height; duration: Theme.slow; easing.type: Easing.OutCubic }
            }
        }
        remove: Transition {
            NumberAnimation { property: "opacity"; to: 0; duration: Theme.med; easing.type: Easing.OutCubic }
        }
        displaced: Transition {
            NumberAnimation { property: "y"; duration: Theme.slow; easing.type: Easing.OutCubic }
        }

        delegate: Rectangle {
            id: toast
            required property int index
            required property string kind
            required property string title
            required property string fileUrl
            required property string folderUrl

            width: stack.width
            implicitHeight: 60
            radius: 12
            color: Theme.color.raised
            border.color: Theme.color.border
            Accessible.role: Accessible.AlertMessage
            Accessible.name: title

            Timer {
                interval: toast.kind === "done" ? 8000 : 6000
                running: !hover.hovered  // reading it keeps it
                onTriggered: toasts.remove(toast.index)
            }
            HoverHandler { id: hover }

            Row {
                x: 14
                anchors.verticalCenter: parent.verticalCenter
                spacing: 12
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 28
                    height: 28
                    radius: 14
                    color: toast.kind === "done" ? Theme.color.goldFill : Theme.color.surface2
                    Icon {
                        anchors.centerIn: parent
                        name: toast.kind === "done" ? "check" : "warning"
                        size: 15
                        color: toast.kind === "done" ? Theme.color.bg : Theme.color.text2
                    }
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    width: stack.width - 28 - 12 - 14 - actions.width - 24
                    text: toast.title
                    elide: Text.ElideMiddle
                    maximumLineCount: 2
                    wrapMode: Text.Wrap
                    color: Theme.color.text
                    font.family: Theme.fontBody
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
            }
            Row {
                id: actions
                anchors.right: parent.right
                anchors.rightMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                Button {
                    visible: toast.fileUrl !== ""
                    small: true
                    variant: "primary"
                    text: qsTr("Open")
                    onClicked: { Qt.openUrlExternally(toast.fileUrl); toasts.remove(toast.index) }
                }
                Button {
                    visible: toast.folderUrl !== ""
                    small: true
                    text: qsTr("Open folder")
                    onClicked: { Qt.openUrlExternally(toast.folderUrl); toasts.remove(toast.index) }
                }
                Button {
                    small: true
                    square: true
                    variant: "ghost"
                    iconName: "cancel"
                    text: qsTr("Dismiss")
                    onClicked: toasts.remove(toast.index)
                }
            }
        }
    }
}
