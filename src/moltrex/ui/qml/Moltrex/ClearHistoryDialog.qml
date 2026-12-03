// SPDX-License-Identifier: GPL-3.0-or-later
// "Clear history": finished downloads leave the list; their files stay unless the user also
// asks for them to go to the Trash (where they can still be restored). Cancel has the focus,
// and the button turns to danger only when files are going too.
import QtQuick
import MoltrexTheme

Modal {
    id: dialog

    required property QtObject app
    property int count: 0

    width: Math.min(460, parent ? parent.width - 32 : 460)

    onOpened: {
        trashBox.checked = false
        cancelButton.forceActiveFocus()
    }

    contentItem: Column {
        spacing: 14

        Text {
            text: qsTr("Clear the history?")
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "clearHistoryText"
            width: parent.width
            wrapMode: Text.Wrap
            text: {
                const one = dialog.count === 1
                const what = one ? qsTr("The finished download leaves the list.")
                                 : qsTr("The %n finished downloads leave the list.", "", dialog.count)
                const files = trashBox.checked
                    ? (one ? qsTr("Its file goes to the Trash, where you can still restore it.")
                           : qsTr("Their files go to the Trash, where you can still restore them."))
                    : (one ? qsTr("Its file stays where it is.") : qsTr("Their files stay where they are."))
                return what + " " + files
            }
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        CheckBox {
            id: trashBox
            objectName: "trashFilesBox"
            width: parent.width
            text: dialog.count === 1 ? qsTr("Also move its file to the Trash")
                                     : qsTr("Also move their files to the Trash")
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                id: cancelButton
                variant: "ghost"
                text: qsTr("Cancel")
                onClicked: dialog.close()
            }
            Button {
                objectName: "clearHistoryButton"
                enabled: dialog.count > 0  // emptied while open (cleared elsewhere): nothing to do
                variant: trashBox.checked ? "danger" : "primary"
                iconName: "trash"
                text: trashBox.checked ? qsTr("Clear and move to Trash") : qsTr("Clear history")
                onClicked: {
                    dialog.app.clearHistory(trashBox.checked)
                    dialog.close()
                }
            }
        }
    }
}
