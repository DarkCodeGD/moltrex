// SPDX-License-Identifier: GPL-3.0-or-later
// Paste one link or many. The full Add dialog (folder, file name, start paused) is its own
// roadmap item; this is the quick way in until then.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.Popup {
    id: popup

    signal submitted(string text)

    modal: true
    focus: true
    anchors.centerIn: T.Overlay.overlay
    width: 520
    padding: 20
    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside

    onOpened: { links.text = ""; links.forceActiveFocus() }

    function submit() {
        if (links.text.trim() === "")
            return
        popup.submitted(links.text)
        popup.close()
    }

    T.Overlay.modal: Rectangle {
        color: Qt.rgba(0, 0, 0, Theme.dark ? 0.55 : 0.25)
        Behavior on opacity { NumberAnimation { duration: Theme.med } }
    }

    enter: Transition {
        ParallelAnimation {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
            NumberAnimation { property: "scale"; from: 0.97; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
        }
    }
    exit: Transition {
        NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast; easing.type: Easing.OutCubic }
    }

    background: Rectangle {
        radius: 12
        color: Theme.color.raised
        border.color: Theme.color.border
    }

    contentItem: Column {
        spacing: 14

        Text {
            text: "Add links"
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }
        Text {
            width: parent.width
            text: "Paste one link per line. Each one starts downloading into your download folder."
            wrapMode: Text.Wrap
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        Rectangle {
            width: parent.width
            height: 120
            radius: 8
            color: Theme.color.bg
            border.color: links.activeFocus ? Theme.color.accentText : Theme.color.border

            T.TextArea {
                id: links
                objectName: "linksField"
                anchors.fill: parent
                padding: 12
                wrapMode: TextEdit.WrapAnywhere
                color: Theme.color.text
                selectionColor: Theme.color.accent
                selectedTextColor: Theme.color.onAccent
                font.family: Theme.fontBody
                font.pixelSize: 13
                Accessible.name: "Links to download"
                Keys.onPressed: event => {
                    if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                            && (event.modifiers & Qt.ControlModifier)) {
                        popup.submit()
                        event.accepted = true
                    }
                }
                Text {
                    x: links.leftPadding
                    y: links.topPadding
                    visible: links.text === ""
                    text: "https://…"
                    color: Theme.color.text2
                    font: links.font
                }
            }
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                variant: "ghost"
                text: "Cancel"
                onClicked: popup.close()
            }
            Button {
                objectName: "addButton"
                variant: "primary"
                iconName: "add"
                text: "Add"
                enabled: links.text.trim() !== ""
                onClicked: popup.submit()
            }
        }
    }
}
