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
            text: "Clear the history?"
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "clearHistoryText"
            width: parent.width
            wrapMode: Text.Wrap
            text: (dialog.count === 1 ? "The finished download leaves the list."
                                      : "The " + dialog.count + " finished downloads leave the list.")
                  + (trashBox.checked ? " Their files go to the Trash, where you can still restore them."
                                      : " Their files stay where they are.")
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        CheckBox {
            id: trashBox
            objectName: "trashFilesBox"
            width: parent.width
            text: "Also move their files to the Trash"
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                id: cancelButton
                variant: "ghost"
                text: "Cancel"
                onClicked: dialog.close()
            }
            Button {
                objectName: "clearHistoryButton"
                enabled: dialog.count > 0  // emptied while open (cleared elsewhere): nothing to do
                variant: trashBox.checked ? "danger" : "primary"
                iconName: "trash"
                text: trashBox.checked ? "Clear and move to Trash" : "Clear history"
                onClicked: {
                    dialog.app.clearHistory(trashBox.checked)
                    dialog.close()
                }
            }
        }
    }
}
