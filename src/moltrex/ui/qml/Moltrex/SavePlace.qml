// SPDX-License-Identifier: GPL-3.0-or-later
// "Save to": where new downloads go, shared by the Add dialog and the browser's question
// (D57): the download folder sorted by type (the default), one category's folder, a folder the
// user picked, or "Another folder…" to pick one. The owner writes the line under it (`hint`),
// because what's worth saying differs: several links' folders, or one file's place and room.
import QtQuick
import QtQuick.Dialogs
import MoltrexTheme

Column {
    id: root

    required property QtObject app
    /// "" = the download folder, sorted by type; a category key ("videos"); or "folder".
    property string place: ""
    property string folderUrl: ""
    property string hint: ""
    /// The hint is a warning (a file that won't fit): drawn to be noticed.
    property bool hintWarning: false
    property string folderTitle: qsTr("Choose where these downloads go")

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

    onPlacesChanged: Qt.callLater(syncPlace)
    spacing: 6

    SectionLabel { text: qsTr("Save to") }
    Select {
        id: saveTo
        objectName: "saveToSelect"
        width: parent.width
        model: root.places
        onActivated: index => {
            const value = valueAt(index)
            if (value === "pick") {
                root.syncPlace()  // stays on the old choice until a folder is picked
                folderDialog.open()
            } else {
                root.choose(value)
            }
        }
    }
    Text {
        objectName: "placeHint"
        width: parent.width
        visible: text !== ""
        wrapMode: Text.Wrap
        text: root.hint
        color: root.hintWarning ? Theme.color.accentText : Theme.color.text2
        font.family: Theme.fontBody
        font.pixelSize: 12
    }

    FolderDialog {
        id: folderDialog
        title: root.folderTitle
        onAccepted: root.useFolder(selectedFolder.toString())
    }
}
