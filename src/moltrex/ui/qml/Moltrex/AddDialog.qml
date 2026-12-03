// SPDX-License-Identifier: GPL-3.0-or-later
// The Add dialog (docs/DESIGN.md, "The Add dialog"): paste one link or many, see at once how
// many Moltrex found, and choose where they go: sorted by type (the default), one category's
// folder, or any folder. One link can also get its own name, and any can wait paused.
// Python finds the links and does the adding (ui/links.py, AppController.addDownloads).
import QtQuick
import QtQuick.Templates as T
import QtQuick.Dialogs
import MoltrexTheme

Modal {
    id: popup

    required property QtObject app

    /// "" = the download folder, sorted by type; a category key ("videos"); or "folder".
    property string place: ""
    property string folderUrl: ""
    property string pending: ""
    /// The links the dialog picked up from the clipboard as it opened ("" = none), so it can
    /// say where they came from until the user changes them.
    property string clipped: ""
    readonly property var scan: app.scanLinks(links.text)
    readonly property int count: scan.links

    /// The "Save to" entries: built from the categories Python knows, plus the folder the user
    /// picked (once there is one), plus "Another folder…" to pick one.
    readonly property var places: {
        const list = [{ text: app.organiseOn ? qsTr("%1, sorted by type").arg(app.downloadFolderText)
                                             : app.downloadFolderText, value: "" }]
        for (const category of app.categories)
            list.push({ text: category.label, value: category.key })
        if (folderUrl !== "")
            list.push({ text: app.placeText(folderUrl), value: "folder" })
        list.push({ text: qsTr("Another folder…"), value: "pick" })
        return list
    }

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
        choose("")
        if (pending !== "") {
            addButton.forceActiveFocus()  // a drop: Enter adds
        } else {
            links.forceActiveFocus()
            links.selectAll()  // a clipboard link is a guess: typing or pasting replaces it
        }
        pending = ""
    }
    onPlacesChanged: Qt.callLater(syncPlace)

    function choose(value) {
        place = value
        syncPlace()
    }
    function syncPlace() {
        const at = saveTo.indexOfValue(place)
        saveTo.currentIndex = at < 0 ? 0 : at
    }
    /// The folder dialog's answer (also how tests pick a folder).
    function useFolder(url) {
        folderUrl = url
        Qt.callLater(choose, "folder")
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

    FolderDialog {
        id: folderDialog
        title: qsTr("Choose where these downloads go")
        onAccepted: popup.useFolder(selectedFolder.toString())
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
        Column {
            width: parent.width
            spacing: 6
            SectionLabel { text: qsTr("Save to") }
            Select {
                id: saveTo
                objectName: "saveToSelect"
                width: parent.width
                model: popup.places
                onActivated: index => {
                    const value = valueAt(index)
                    if (value === "pick") {
                        popup.syncPlace()  // stays on the old choice until a folder is picked
                        folderDialog.open()
                    } else {
                        popup.choose(value)
                    }
                }
            }
            Text {
                objectName: "placeHint"
                width: parent.width
                wrapMode: Text.Wrap
                text: popup.place === "" && popup.app.organiseOn
                    ? qsTr("Each file goes into a folder for its type, like %1.")
                        .arg(popup.app.placeText("videos"))
                    : qsTr("Saves to %1.")
                        .arg(popup.app.placeText(popup.place === "folder" ? popup.folderUrl : popup.place))
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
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
