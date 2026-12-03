// SPDX-License-Identifier: GPL-3.0-or-later
// The Add dialog (docs/DESIGN.md, "The Add dialog"): paste one link or many, see at once how
// many Moltrex found, and choose where they go: sorted by type (the default), one category's
// folder, or any folder. One link can also get its own name, and any can wait paused.
// Python finds the links and does the adding (ui/links.py, AppController.addDownloads).
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

Modal {
    id: popup

    required property QtObject app

    property alias place: savePlace.place
    property alias folderUrl: savePlace.folderUrl
    property string pending: ""
    /// The links the dialog picked up from the clipboard as it opened ("" = none), so it can
    /// say where they came from until the user changes them.
    property string clipped: ""
    readonly property var scan: app.scanLinks(links.text)
    readonly property int count: scan.links

    /// Open with links already in (a drop): Enter adds them. Already open: they join the
    /// links in the box (a second drop while choosing a folder for the first).
    function openWith(text) {
        if (opened) {
            links.text = links.text.trim() === "" ? text : links.text.replace(/\s*$/, "\n") + text
            return
        }
        pending = text
        open()
    }

    onOpened: {
        clipped = pending === "" ? app.clipboardLinks() : ""
        links.text = pending !== "" ? pending : clipped
        nameField.text = ""
        paused.checked = app.startPaused
        savePlace.choose("")
        if (pending !== "") {
            addButton.forceActiveFocus()  // a drop: Enter adds
        } else {
            links.forceActiveFocus()
            links.selectAll()  // a clipboard link is a guess: typing or pasting replaces it
        }
        pending = ""
    }
    /// The folder dialog's answer (also how tests pick a folder).
    function useFolder(url) {
        savePlace.useFolder(url)
    }

    function submit() {
        if (count === 0)
            return
        app.addDownloads(links.text,
                         place === "folder" ? "" : place,
                         place === "folder" ? folderUrl : "",
                         count === 1 ? nameField.text : "",
                         paused.checked)
        close()
    }

    contentItem: Column {
        spacing: 14

        // Enter adds, from anywhere but the links box (where it starts a new line).
        Keys.onReturnPressed: popup.submit()
        Keys.onEnterPressed: popup.submit()

        Text {
            text: qsTr("Add downloads")
            color: Theme.color.text
            font.family: Theme.fontDisplay
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }

        // --- the links --------------------------------------------------------------------
        Rectangle {
            width: parent.width
            height: 120
            radius: 8
            color: Theme.color.bg
            border.color: links.activeFocus ? Theme.color.accentText : Theme.color.border
            Behavior on border.color { ColorAnimation { duration: Theme.fast } }

            T.ScrollView {
                anchors.fill: parent
                T.TextArea {
                    id: links
                    objectName: "linksField"
                    padding: 12
                    wrapMode: TextEdit.WrapAnywhere
                    color: Theme.color.text
                    selectionColor: Theme.color.accent
                    selectedTextColor: Theme.color.onAccent
                    font.family: Theme.fontBody
                    font.pixelSize: 13
                    Accessible.name: qsTr("Links to download")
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
                        text: qsTr("Paste links here, one per line")
                        color: Theme.color.text2
                        font: links.font
                    }
                }
            }
        }

        // What Moltrex found, as you type.
        Row {
            spacing: 8
            height: 18
            Icon {
                anchors.verticalCenter: parent.verticalCenter
                name: popup.count > 0 ? "check" : "link"
                size: 14
                color: popup.count > 0 ? Theme.color.accentText : Theme.color.text2
            }
            Text {
                objectName: "scanText"
                anchors.verticalCenter: parent.verticalCenter
                text: {
                    if (links.text.trim() === "")
                        return qsTr("Links start with https:// or magnet:")
                    if (popup.count === 0)
                        return qsTr("No links found yet. A link starts with https:// or magnet:")
                    const words = [popup.count === 1 ? qsTr("1 link ready")
                                                     : qsTr("%n links ready", "", popup.count)]
                    if (popup.clipped !== "" && links.text === popup.clipped)
                        words.push(qsTr("from the clipboard"))
                    const skipped = popup.scan.skipped
                    if (skipped === 1)
                        words.push(qsTr("1 line without a link is skipped"))
                    else if (skipped > 1)
                        words.push(qsTr("%n lines without a link are skipped", "", skipped))
                    return words.join(" · ")
                }
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
        }

        // --- one link: its own name -------------------------------------------------------
        Item {
            width: parent.width
            height: popup.count === 1 ? nameColumn.implicitHeight : 0
            opacity: popup.count === 1 ? 1 : 0
            visible: opacity > 0
            clip: true
            Behavior on height { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }
            Behavior on opacity { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }

            Column {
                id: nameColumn
                width: parent.width
                spacing: 6
                SectionLabel { text: qsTr("Save as") }
                TextField {
                    id: nameField
                    objectName: "nameField"
                    width: parent.width
                    placeholderText: qsTr("The name the website gives it")
                }
            }
        }

        // --- where they go ----------------------------------------------------------------
        SavePlace {
            id: savePlace
            width: parent.width
            app: popup.app
            hint: place === "" && popup.app.organiseOn
                ? qsTr("Each file goes into a folder for its type, like %1.")
                    .arg(popup.app.placeText("videos"))
                : qsTr("Saves to %1.")
                    .arg(popup.app.placeText(place === "folder" ? folderUrl : place))
        }

        CheckBox {
            id: paused
            objectName: "pausedBox"
            width: parent.width
            text: qsTr("Add paused, and start later")
        }

        Row {
            anchors.right: parent.right
            spacing: 8
            Button {
                variant: "ghost"
                text: qsTr("Cancel")
                onClicked: popup.close()
            }
            Button {
                id: addButton
                objectName: "addButton"
                variant: "primary"
                iconName: "add"
                text: popup.count > 1 ? qsTr("Add %n downloads", "", popup.count) : qsTr("Add download")
                enabled: popup.count > 0
                onClicked: popup.submit()
            }
        }
    }
}
