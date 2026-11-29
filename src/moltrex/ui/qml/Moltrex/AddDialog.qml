// SPDX-License-Identifier: GPL-3.0-or-later
// The Add dialog (docs/DESIGN.md, "The Add dialog"): paste one link or many, see at once how
// many Moltrex found, and choose where they go: sorted by type (the default), one category's
// folder, or any folder. One link can also get its own name, and any can wait paused.
// Python finds the links and does the adding (ui/links.py, AppController.addDownloads).
import QtQuick
import QtQuick.Templates as T
import QtQuick.Dialogs
import MoltrexTheme

T.Popup {
    id: popup

    required property QtObject app

    /// "" = the download folder, sorted by type; a category key ("videos"); or "folder".
    property string place: ""
    property string folderUrl: ""
    property string pending: ""
    readonly property var scan: app.scanLinks(links.text)
    readonly property int count: scan.links

    /// The "Save to" entries: built from the categories Python knows, plus the folder the user
    /// picked (once there is one), plus "Another folder…" to pick one.
    readonly property var places: {
        const list = [{ text: app.organiseOn ? app.downloadFolderText + ", sorted by type"
                                             : app.downloadFolderText, value: "" }]
        for (const category of app.categories)
            list.push({ text: category.label, value: category.key })
        if (folderUrl !== "")
            list.push({ text: app.placeText(folderUrl), value: "folder" })
        list.push({ text: "Another folder…", value: "pick" })
        return list
    }

    modal: true
    focus: true
    anchors.centerIn: T.Overlay.overlay
    width: Math.min(560, (T.Overlay.overlay ? T.Overlay.overlay.width : 560) - 32)
    // Templates leave a popup's size to the style, and we are the style: without this the
    // popup is 0 px tall (no background, content spilling out of the middle of the window).
    implicitHeight: implicitContentHeight + topPadding + bottomPadding
    padding: 22
    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside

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
        links.text = pending
        nameField.text = ""
        paused.checked = app.startPaused
        choose("")
        if (pending !== "")
            addButton.forceActiveFocus()
        else
            links.forceActiveFocus()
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
        title: "Choose where these downloads go"
        onAccepted: popup.useFolder(selectedFolder.toString())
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

        // Enter adds, from anywhere but the links box (where it starts a new line).
        Keys.onReturnPressed: popup.submit()
        Keys.onEnterPressed: popup.submit()

        Text {
            text: "Add downloads"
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
                        text: "Paste links here, one per line"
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
                        return "Links start with https:// or magnet:"
                    if (popup.count === 0)
                        return "No links found yet. A link starts with https:// or magnet:"
                    let words = popup.count === 1 ? "1 link ready" : popup.count + " links ready"
                    const skipped = popup.scan.skipped
                    if (skipped > 0)
                        words += " · " + (skipped === 1 ? "1 line without a link is skipped"
                                                        : skipped + " lines without a link are skipped")
                    return words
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
                SectionLabel { text: "Save as" }
                TextField {
                    id: nameField
                    objectName: "nameField"
                    width: parent.width
                    placeholderText: "The name the website gives it"
                }
            }
        }

        // --- where they go ----------------------------------------------------------------
        Column {
            width: parent.width
            spacing: 6
            SectionLabel { text: "Save to" }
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
                    ? "Each file goes into a folder for its type, like " + popup.app.placeText("videos") + "."
                    : "Saves to " + popup.app.placeText(popup.place === "folder" ? popup.folderUrl : popup.place) + "."
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
        }

        CheckBox {
            id: paused
            objectName: "pausedBox"
            width: parent.width
            text: "Add paused, and start later"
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
                id: addButton
                objectName: "addButton"
                variant: "primary"
                iconName: "add"
                text: popup.count > 1 ? "Add " + popup.count + " downloads" : "Add download"
                enabled: popup.count > 0
                onClicked: popup.submit()
            }
        }
    }
}
