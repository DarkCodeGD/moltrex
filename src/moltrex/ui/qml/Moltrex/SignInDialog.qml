// SPDX-License-Identifier: GPL-3.0-or-later
// A site wants a username and password before it sends the file (D33, D52). It opens by
// itself whenever `logins.current` holds a question, one site at a time; the password goes
// straight to `logins.submit` and is cleared from the field as the dialog closes.
// The realm is the server's own text: shown as plain text, never as markup (golden rule 4).
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

Modal {
    id: dialog

    required property QtObject logins
    readonly property var ask: logins.current
    readonly property bool asking: ask.jobId !== undefined
    /// Answered (or cancelled) by the user, so closing mustn't dismiss it a second time.
    property bool answered: false

    width: Math.min(440, parent ? parent.width - 32 : 440)
    closePolicy: T.Popup.CloseOnEscape  // a stray click outside mustn't throw the typing away

    onAskingChanged: if (asking) show(); else if (opened) close()
    onAskChanged: if (asking && opened) fill()  // the next site in line
    Component.onCompleted: if (asking) show()

    function show() {
        fill()
        open()
    }
    function fill() {
        answered = false
        user.text = ask.username || ""
        pass.text = ""
        remember.checked = false
        if (user.text === "")
            user.forceActiveFocus()
        else
            pass.forceActiveFocus()
    }
    function signIn() {
        if (user.text === "")
            return
        answered = true
        logins.submit(user.text, pass.text, remember.checked)
        pass.text = ""
    }
    onOpened: fill()
    onClosed: {
        pass.text = ""
        if (!answered)
            logins.dismiss()  // Escape or Cancel: the download waits; its card asks again
        answered = false
        if (asking)
            Qt.callLater(show)  // another site is waiting its turn
    }

    contentItem: Column {
        spacing: 14

        Text {
            objectName: "signInTitle"
            width: parent.width
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: qsTr("Sign in to %1").arg(dialog.ask.host || "")
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }
        Text {
            objectName: "signInText"
            width: parent.width
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: {
                const host = dialog.ask.host || ""
                return dialog.ask.realm
                    // Both gaps in one pass: chained .arg() would read a "%2" inside the host.
                    ? qsTr("%1 wants a username and password before it sends the file. It calls "
                           + "this “%2”.").replace(/%([12])/g, (_, i) => i === "1" ? host : dialog.ask.realm)
                    : qsTr("%1 wants a username and password before it sends the file.").arg(host)
            }
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        Text {
            objectName: "signInProblem"
            visible: dialog.ask.rejected === true
            width: parent.width
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: dialog.ask.savedFailed
                ? qsTr("The saved username and password didn't work, so Moltrex forgot them. "
                       + "Enter them again.")
                : qsTr("That username or password didn't work. Check them and try again.")
            color: Theme.color.crimson
            font.family: Theme.fontBody
            font.pixelSize: 13
        }
        TextField {
            id: user
            objectName: "signInUser"
            width: parent.width
            placeholderText: qsTr("Username")
            inputMethodHints: Qt.ImhNoAutoUppercase | Qt.ImhNoPredictiveText
            KeyNavigation.tab: pass
            onAccepted: pass.forceActiveFocus()
        }
        TextField {
            id: pass
            objectName: "signInPassword"
            width: parent.width
            placeholderText: qsTr("Password")
            echoMode: TextInput.Password
            inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            KeyNavigation.tab: remember
            onAccepted: dialog.signIn()
        }
        CheckBox {
            id: remember
            objectName: "signInRemember"
            visible: dialog.ask.canRemember === true
            width: parent.width
            text: qsTr("Remember for this site")
        }
        Text {
            visible: remember.visible
            width: parent.width
            wrapMode: Text.Wrap
            text: qsTr("Kept in your system's keyring, like your Wi-Fi passwords. Moltrex sends it only "
                + "to this site.")
            color: Theme.color.text2
            font.family: Theme.fontBody
            font.pixelSize: 12
        }
        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                objectName: "signInCancel"
                variant: "ghost"
                text: qsTr("Cancel")
                onClicked: dialog.close()
            }
            Button {
                objectName: "signInButton"
                variant: "primary"
                text: qsTr("Sign in")
                enabled: user.text !== ""
                onClicked: dialog.signIn()
            }
        }
    }
}
