// SPDX-License-Identifier: GPL-3.0-or-later
// Asked the first time the window closes (D44): keep downloading from the tray, or quit.
// The answer is remembered (Settings → Behaviour changes it). "Keep running" has the focus:
// it's the choice that never loses a download.
import QtQuick
import MoltrexTheme

Modal {
    id: dialog

    required property QtObject app
    /// The window should hide now (the user chose the tray). Sent once the dialog has faded
    /// out: a hidden window stops animating, and the half-faded dialog would wait for it.
    signal keep()
    property bool keeping: false

    width: Math.min(480, parent ? parent.width - 32 : 480)

    onOpened: {
        keeping = false
        keepButton.forceActiveFocus()
    }
    onClosed: {
        if (keeping) {
            keeping = false
            keep()
        }
    }

    contentItem: Column {
        spacing: 14

        Keys.onReturnPressed: keepButton.clicked()
        Keys.onEnterPressed: keepButton.clicked()

        Text {
            width: parent.width
            wrapMode: Text.Wrap
            text: qsTr("Keep downloading in the background?")
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "closeText"
            width: parent.width
            wrapMode: Text.Wrap
            text: {
                const running = dialog.app.activeCount + dialog.app.queuedCount
                const how = qsTr("Moltrex can keep working from its icon next to the clock; "
                                 + "click it to come back.")
                if (running === 0)
                    return how
                return (running === 1 ? qsTr("1 download is still going.")
                                      : qsTr("%n downloads are still going.", "", running)) + " " + how
            }
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        Text {
            width: parent.width
            wrapMode: Text.Wrap
            text: qsTr("Moltrex remembers your answer. You can change it in Settings.")
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                objectName: "closeQuitButton"
                variant: "ghost"
                text: qsTr("Quit Moltrex")
                onClicked: {
                    dialog.close()
                    dialog.app.chooseClose("quit")  // quits once the answer is saved
                }
            }
            Button {
                id: keepButton
                objectName: "closeKeepButton"
                variant: "primary"
                text: qsTr("Keep running in the tray")
                onClicked: {
                    dialog.app.chooseClose("tray")
                    dialog.keeping = true
                    dialog.close()
                }
            }
        }
    }
}
