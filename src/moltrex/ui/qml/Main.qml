// SPDX-License-Identifier: GPL-3.0-or-later
// The main window (docs/DESIGN.md, "Layout"): sidebar | speed graph + list | inspector, both
// side panels full height. QML only draws and forwards clicks: every number, word and action
// comes from Python (D40).
import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs
import MoltrexTheme
import Moltrex

Controls.ApplicationWindow {
    id: root

    required property QtObject app
    /// Sites that want a username and password (D52): the sign-in dialog shows its question.
    required property QtObject logins
    required property var jobs
    required property var selected

    /// Started at login (--background): wait in the tray instead of opening, if there is one.
    property bool startHidden: false
    /// The desktop shows tray icons (KDE does; tests switch it on, offscreen has none).
    property bool hasTray: tray.available

    /// The download the inspector shows ("" = none). Kept by id, so it survives re-sorting.
    property string selectedId: ""
    /// Narrow windows: the inspector drops below the list, then the sidebar folds away.
    readonly property bool narrow: width < 1120
    readonly property bool cramped: width < 860
    property bool sidebarOpen: false
    /// The Settings page covers the downloads (D46).
    property bool settingsOpen: false
    function openSettings(section) {
        root.app.refreshAutostart()  // System Settings may have changed it meanwhile
        if (section)
            settingsPage.section = section
        root.settingsOpen = true
    }

    // The saved colours (Settings → Behaviour, or the sun/moon button).
    Binding { target: Theme; property: "mode"; value: root.app.themeMode }

    width: 1360
    height: 820
    minimumWidth: 640
    minimumHeight: 480
    visible: false  // shown in Component.onCompleted, unless it starts in the tray
    title: qsTr("Moltrex")
    color: Theme.color.bg
    font.family: Theme.fontBody
    Behavior on color { ColorAnimation { duration: Theme.med } }

    onSelectedIdChanged: root.selected.jobId = selectedId

    Component.onCompleted: showUnlessInTray()
    /// Up at start, unless it's a login start and there's a tray to wait in.
    function showUnlessInTray() {
        if (!root.startHidden || !root.hasTray)
            root.show()
    }

    /// Up and in front: what a left click on the tray icon hides.
    function bringForward() {
        if (root.visibility === Window.Minimized)
            root.showNormal()
        root.show()
        root.raise()
        root.requestActivate()
    }

    // Closing the window (D44): with no tray it quits (nothing would be left to click);
    // otherwise it does what the user chose, and asks the first time.
    onClosing: close => {
        const action = root.hasTray ? root.app.closeAction : "quit"
        if (action === "quit") {
            root.app.quitApp()
            return
        }
        close.accepted = false
        if (action === "tray")
            root.hide()
        else
            closeDialog.open()
    }

    Tray {
        id: tray
        objectName: "tray"
        app: root.app
        windowShown: root.visible && root.active && root.visibility !== Window.Minimized
        onShowRequested: root.bringForward()
        onHideRequested: root.hide()
        onAddRequested: {
            root.bringForward()
            addDialog.open()
        }
    }

    SignInDialog {
        id: signInDialog
        objectName: "signInDialog"
        logins: root.logins
    }

    CloseDialog {
        id: closeDialog
        objectName: "closeDialog"
        app: root.app
        onKeep: root.hide()
    }

    // The shared clock ticks only while someone can see it move (docs/DESIGN.md).
    Binding {
        target: Clock
        property: "active"
        value: root.visible && root.visibility !== Window.Minimized && root.app.activeCount > 0
    }

    Connections {
        target: root.app
        function onShowRequested() { root.bringForward() }
        function onNotice(text) { toasts.notice(text) }
        function onDownloadFinished(name, fileUrl, folderUrl) { toasts.finished(name, fileUrl, folderUrl) }
        function onLinksDropped(text) { addDialog.openWith(text) }
    }

    // A download that leaves the list (removed) leaves the inspector too. Checked once the
    // change is over: picking another job also removes a row first (the old one) and only
    // then inserts the new one, and that moment in between must not drop the new pick.
    function dropIfGone() {
        if (root.selected.rowCount() === 0)
            root.selectedId = ""
    }
    Connections {
        target: root.selected
        function onRowsRemoved() { Qt.callLater(root.dropIfGone) }
        function onModelReset() { Qt.callLater(root.dropIfGone) }
    }

    Shortcut { sequences: [StandardKey.New, "Ctrl+L"]; onActivated: addDialog.open() }
    Shortcut { sequences: [StandardKey.Find]; onActivated: search.forceActiveFocus() }
    Shortcut { sequences: [StandardKey.Preferences, "Ctrl+,"]; onActivated: root.openSettings() }
    // Ctrl+V on the window: the Add dialog, which picks up a copied link (D44). A text field
    // with the focus (search, Settings) keeps its own paste.
    Shortcut {
        sequences: [StandardKey.Paste]
        enabled: !root.settingsOpen
        onActivated: addDialog.open()
    }

    /// What the empty list says, for the sidebar's view, category and search (D53).
    function emptyWords() {
        if (root.app.allCount === 0)
            return { icon: "download", title: qsTr("No downloads yet"),
                     body: qsTr("Add a link to start. Moltrex keeps going if your connection drops, "
                         + "and picks up where it left off after a restart.") }
        if (root.jobs.search !== "")
            return { icon: "search", title: qsTr("No downloads match “%1”").arg(root.jobs.search),
                     body: qsTr("Search looks at names and websites.") }
        const inType = root.jobs.category !== ""  // whole sentences: a translation can't glue on parts
        switch (root.jobs.group) {
        case "active": return { icon: "download", title: qsTr("Nothing downloading right now"),
                                 body: qsTr("Downloads show here while they run.") }
        case "queued": return { icon: "clock",
                                title: inType ? qsTr("Nothing waiting of this type") : qsTr("Nothing waiting"),
                                body: qsTr("When more downloads are added than run at once, the "
                                    + "rest wait here.") }
        case "paused": return { icon: "pause",
                                title: inType ? qsTr("Nothing paused of this type") : qsTr("Nothing paused"),
                                body: "" }
        case "done": return { icon: "check",
                              title: inType ? qsTr("No finished downloads of this type yet")
                                            : qsTr("No finished downloads yet"),
                              body: qsTr("Finished downloads stay here as your history.") }
        case "failed": return { icon: "check", title: qsTr("Nothing needs attention"),
                                body: qsTr("Downloads that stop with a problem show here, with what "
                                    + "to do about it.") }
        default: return { icon: "search", title: qsTr("No downloads of this type"), body: "" }
        }
    }

    AddDialog {
        id: addDialog
        objectName: "addDialog"
        app: root.app
    }

    ClearHistoryDialog {
        id: clearHistory
        objectName: "clearHistoryDialog"
        app: root.app
        count: root.app.doneCount
    }

    // A category filter whose last download left (cleared, removed) would show an empty list
    // with nothing in the sidebar to explain it: back to all types.
    Connections {
        target: root.app
        function onCategoriesChanged() {
            const picked = root.jobs.category
            if (picked !== "" && !root.app.categoryCounts.some(c => c.key === picked))
                root.jobs.category = ""
        }
    }

    FolderDialog {
        id: downloadFolderPicker
        title: qsTr("Choose where downloads go")
        onAccepted: {
            const problem = root.app.setDownloadFolder(selectedFolder.toString())
            if (problem !== "")
                toasts.notice(problem)
        }
    }

    FolderDialog {
        id: folderDialog
        property string jobId: ""
        title: qsTr("Choose a folder for this download")
        onAccepted: root.app.changeFolder(jobId, selectedFolder.toString())
    }

    // --- the top bar -----------------------------------------------------------------------
    header: Rectangle {
        implicitHeight: 64
        color: Theme.color.surface
        Behavior on color { ColorAnimation { duration: Theme.med } }
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.color.border }

        Row {
            x: 16
            anchors.verticalCenter: parent.verticalCenter
            spacing: 10
            Button {
                objectName: "filtersButton"
                visible: root.cramped && !root.settingsOpen
                square: true
                variant: "ghost"
                iconName: "settings"
                text: qsTr("Filters")
                onClicked: root.sidebarOpen = !root.sidebarOpen
            }
            Logo { anchors.verticalCenter: parent.verticalCenter; visible: !root.cramped }
            Item { width: 8; height: 1; visible: !root.cramped }
            Button {
                objectName: "addLinkButton"
                variant: "primary"
                iconName: "add"
                text: qsTr("Add link")
                onClicked: addDialog.open()
            }
            Button {
                objectName: "resumeAllButton"
                iconName: "resume"
                text: qsTr("Resume all")
                square: root.narrow
                enabled: root.app.pausedCount > 0
                onClicked: root.app.resumeAll()
            }
            Button {
                objectName: "pauseAllButton"
                iconName: "pause"
                text: qsTr("Pause all")
                square: root.narrow
                enabled: root.app.activeCount + root.app.queuedCount > 0
                onClicked: root.app.pauseAll()
            }
        }
        Row {
            anchors.right: parent.right
            anchors.rightMargin: 16
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            TextField {
                id: search
                objectName: "searchField"
                width: root.cramped ? 180 : 280
                iconName: "search"
                placeholderText: qsTr("Search downloads")
                onTextChanged: root.jobs.search = text
                Keys.onEscapePressed: text = ""
            }
            Button {
                objectName: "themeButton"
                square: true
                variant: "ghost"
                iconName: Theme.dark ? "sun" : "moon"
                text: Theme.dark ? qsTr("Use the light theme") : qsTr("Use the dark theme")
                onClicked: root.app.setSetting("app", "theme", Theme.dark ? "light" : "dark")
            }
            Button {
                objectName: "settingsButton"
                square: true
                variant: "ghost"
                iconName: "gear"
                text: qsTr("Settings")
                onClicked: root.settingsOpen ? root.settingsOpen = false : root.openSettings()
            }
        }
    }

    // --- the status bar ----------------------------------------------------------------------
    footer: Rectangle {
        implicitHeight: 36
        color: Theme.color.surface
        Behavior on color { ColorAnimation { duration: Theme.med } }
        Rectangle { width: parent.width; height: 1; color: Theme.color.border }
        Text {
            objectName: "statusCounts"
            x: 16
            anchors.verticalCenter: parent.verticalCenter
            text: root.app.summary
            color: Theme.color.text2
            font.pixelSize: 12
        }
        Text {
            objectName: "statusSpace"
            anchors.right: parent.right
            anchors.rightMargin: 16
            anchors.verticalCenter: parent.verticalCenter
            text: root.app.spaceText
            color: Theme.color.text2
            font.pixelSize: 12
            font.features: { "tnum": 1 }
        }
    }

    // --- the body ----------------------------------------------------------------------------
    // The downloads (sidebar | graph + list | inspector), or Settings over them: a short
    // cross-fade with a little slide, the same ease-out as everything else.
    SettingsPage {
        id: settingsPage
        objectName: "settingsPage"
        anchors.fill: parent
        z: 3
        app: root.app
        opacity: root.settingsOpen ? 1 : 0
        visible: opacity > 0
        transform: Translate { x: root.settingsOpen ? 0 : 24; Behavior on x { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } } }
        Behavior on opacity { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }
        onBack: root.settingsOpen = false
        onVisibleChanged: if (visible) forceActiveFocus()
    }
    Item {
        id: downloadsView
        objectName: "downloadsView"
        anchors.fill: parent
        opacity: root.settingsOpen ? 0 : 1
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }

        // Left, full height: filters by state.
        Rectangle {
            id: sidebar
            objectName: "sidebar"
            width: 224
            height: parent.height
            x: root.cramped ? (root.sidebarOpen ? 0 : -width) : 0
            z: 2
            color: Theme.color.surface
            Behavior on x { NumberAnimation { duration: Theme.slow; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: Theme.med } }
            Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.color.border }

            Flickable {
                anchors.fill: parent
                anchors.rightMargin: 1
                contentHeight: navColumn.implicitHeight + 28
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }

                Column {
                    id: navColumn
                    x: 10
                    y: 14
                    width: sidebar.width - 21
                    spacing: 2
                    SectionLabel { x: 10; text: qsTr("Downloads"); bottomPadding: 6 }
                    Repeater {
                        model: [
                            { group: "all", label: qsTr("All"), count: () => root.app.allCount },
                            { group: "active", label: qsTr("Downloading"), count: () => root.app.activeCount },
                            { group: "queued", label: qsTr("Up next"), count: () => root.app.queuedCount },
                            { group: "paused", label: qsTr("Paused"), count: () => root.app.pausedCount },
                            { group: "done", label: qsTr("Finished"), count: () => root.app.doneCount },
                            { group: "failed", label: qsTr("Needs attention"), count: () => root.app.failedCount }
                        ]
                        NavItem {
                            required property var modelData
                            objectName: "nav_" + modelData.group
                            width: parent.width
                            text: modelData.label
                            count: modelData.count()
                            current: root.jobs.group === modelData.group
                            onClicked: {
                                root.jobs.group = modelData.group
                                root.sidebarOpen = false
                            }
                        }
                    }

                    // By kind of file (D30's folders), only the kinds there are. Combines with
                    // the state above: "Finished" + "Videos" is every finished video.
                    Column {
                        width: parent.width
                        spacing: 2
                        visible: root.app.categoryCounts.length > 0
                        SectionLabel { x: 10; text: qsTr("Categories"); topPadding: 18; bottomPadding: 6 }
                        NavItem {
                            objectName: "nav_type_all"
                            width: parent.width
                            text: qsTr("All types")
                            count: root.app.allCount
                            current: root.jobs.category === ""
                            onClicked: {
                                root.jobs.category = ""
                                root.sidebarOpen = false
                            }
                        }
                        Repeater {
                            model: root.app.categoryCounts
                            NavItem {
                                required property var modelData
                                objectName: "nav_type_" + modelData.key
                                width: parent.width
                                text: modelData.label
                                count: modelData.count
                                current: root.jobs.category === modelData.key
                                onClicked: {
                                    root.jobs.category = modelData.key
                                    root.sidebarOpen = false
                                }
                            }
                        }
                    }
                }
            }
        }

        // Right, full height (or below the list when narrow): the inspector.
        Rectangle {
            id: inspectorPanel
            objectName: "inspectorPanel"
            // Sized from the body, never from the centre column (which is sized from this).
            // Narrow: it slides up from below only while a download is picked, and never takes
            // more than half the height (the list is what a narrow window is for).
            width: root.narrow ? parent.width - x : 340
            height: !root.narrow ? parent.height
                : root.selectedId !== "" ? Math.min(320, Math.round(parent.height * 0.5)) : 0
            visible: height > 0
            clip: true
            Behavior on height {
                enabled: root.narrow
                NumberAnimation { duration: Theme.slow; easing.type: Easing.OutCubic }
            }
            x: root.narrow ? (root.cramped ? 0 : sidebar.width) : parent.width - 340
            y: root.narrow ? parent.height - height : 0
            color: Theme.color.surface
            Behavior on color { ColorAnimation { duration: Theme.med } }
            Rectangle {
                width: root.narrow ? parent.width : 1
                height: root.narrow ? 1 : parent.height
                color: Theme.color.border
            }

            Repeater {
                model: root.selected
                Inspector {
                    width: inspectorPanel.width
                    height: inspectorPanel.height
                    app: root.app
                    topRightInset: root.narrow ? 36 : 0
                    onChooseFolder: id => { folderDialog.jobId = id; folderDialog.open() }
                    onProxySettings: root.openSettings("network")
                    onSignIn: id => root.logins.signIn(id)
                }
            }
            // Narrow: closes the panel (Esc in the list does the same).
            Button {
                objectName: "closeInspector"
                // Its own condition, not only the hidden panel's: a Shape (its icon) that was
                // drawn once keeps being drawn after an ancestor hides, so a resize to narrow
                // left a stray ✕ over the status bar (2026-12-03).
                visible: root.narrow && root.selectedId !== ""
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 10
                z: 1
                small: true
                square: true
                variant: "ghost"
                iconName: "cancel"
                text: qsTr("Close the details")
                onClicked: root.selectedId = ""
            }
            EmptyState {
                objectName: "nothingSelected"
                anchors.centerIn: parent
                width: parent.width - 48
                visible: root.selectedId === "" && !root.narrow
                iconName: "download"
                title: qsTr("Nothing selected")
                body: qsTr("Pick a download to see its details and what you can do with it.")
            }
        }

        // Middle: the speed panel, then the list.
        Item {
            id: centre
            x: root.cramped ? 0 : sidebar.width
            width: parent.width - x - (root.narrow ? 0 : inspectorPanel.width)
            height: parent.height - (root.narrow ? inspectorPanel.height : 0)

            SpeedGraph {
                id: graph
                objectName: "speedGraph"
                x: 14
                y: 14
                width: parent.width - 28
                height: implicitHeight
                // a short column (the details open below): the list needs the rows more
                squeezed: centre.height < 480
                history: root.app.speedHistory
                totalText: root.app.totalSpeedText
                peakText: root.app.peakText
                limitText: root.app.limitText
            }

            // The Finished view is the history: it says so, and offers to clear it.
            Item {
                id: historyBar
                objectName: "historyBar"
                readonly property bool shown: root.jobs.group === "done" && root.app.doneCount > 0
                x: 14
                y: graph.y + graph.height + 14
                width: parent.width - 28
                height: shown ? 50 : 0  // 40 for the strip, 10 for the gap: both glide
                opacity: shown ? 1 : 0
                visible: opacity > 0
                Behavior on height { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }
                Behavior on opacity { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }

                Text {
                    anchors.left: parent.left
                    anchors.right: clearButton.left
                    anchors.rightMargin: 12
                    anchors.verticalCenter: clearButton.verticalCenter
                    text: qsTr("Finished downloads stay here as your history. Removing an entry keeps its file.")
                    elide: Text.ElideRight
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
                Button {
                    id: clearButton
                    objectName: "clearHistoryOpen"
                    anchors.right: parent.right
                    y: 4
                    small: true
                    variant: "ghost"
                    iconName: "trash"
                    text: qsTr("Clear history…")
                    onClicked: clearHistory.open()
                }
            }

            Rectangle {
                id: listBox
                x: 14
                y: historyBar.y + historyBar.height
                width: parent.width - 28
                height: parent.height - y - 14
                radius: 10
                color: Theme.color.surface
                border.color: Theme.color.border
                clip: true
                Behavior on color { ColorAnimation { duration: Theme.med } }

                // The column header, sharing ListColumns with every row.
                Item {
                    id: listHeader
                    width: parent.width
                    height: 38
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.color.border }
                    Row {
                        x: ListColumns.padding
                        height: parent.height
                        spacing: ListColumns.gap
                        component Head: SectionLabel {
                            anchors.verticalCenter: parent.verticalCenter
                            font.letterSpacing: 0.4
                        }
                        Head { width: ListColumns.name(listHeader.width); text: qsTr("Name") }
                        Head { width: ListColumns.size; text: qsTr("Size"); horizontalAlignment: Text.AlignRight }
                        Head { width: ListColumns.progress(listHeader.width); text: qsTr("Progress") }
                        Head { width: ListColumns.speed; text: qsTr("Speed"); horizontalAlignment: Text.AlignRight }
                        Head { width: ListColumns.left; text: qsTr("Left"); horizontalAlignment: Text.AlignRight }
                        Head { width: ListColumns.status; text: qsTr("Status") }
                    }
                }

                ListView {
                    id: list
                    objectName: "jobList"
                    anchors.top: listHeader.bottom
                    anchors.bottom: parent.bottom
                    width: parent.width
                    clip: true
                    model: root.jobs
                    focus: true
                    // Selection follows the user only: a download arriving or the list
                    // re-sorting moves currentIndex too, and must not pick anything.
                    keyNavigationEnabled: false
                    highlightFollowsCurrentItem: false
                    function step(by) {
                        if (count === 0)
                            return
                        const from = root.selectedId === "" ? (by > 0 ? -1 : count) : currentIndex
                        currentIndex = Math.max(0, Math.min(count - 1, from + by))
                        positionViewAtIndex(currentIndex, ListView.Contain)
                        root.selectedId = currentItem ? currentItem.jobId : ""
                    }
                    Keys.onEscapePressed: root.selectedId = ""
                    Keys.onUpPressed: step(-1)
                    Keys.onDownPressed: step(1)
                    Keys.onSpacePressed: {
                        if (root.selectedId === "" || !currentItem)
                            return
                        if (currentItem.stateKey === "paused")
                            root.app.resume(root.selectedId)
                        else if (currentItem.stateKey === "active" || currentItem.stateKey === "queued")
                            root.app.pause(root.selectedId)
                    }
                    boundsBehavior: Flickable.StopAtBounds
                    reuseItems: false
                    Accessible.role: Accessible.List
                    Accessible.name: qsTr("Downloads")
                    Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }


                    delegate: JobRow {
                        selected: jobId === root.selectedId
                        onPicked: {
                            list.currentIndex = index
                            list.forceActiveFocus()
                            root.selectedId = jobId
                        }
                    }

                    // Motion explains a change: rows arrive, leave and make room.
                    add: Transition {
                        ParallelAnimation {
                            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
                            NumberAnimation { property: "x"; from: 12; to: 0; duration: Theme.med; easing.type: Easing.OutCubic }
                        }
                    }
                    remove: Transition {
                        NumberAnimation { property: "opacity"; to: 0; duration: Theme.med; easing.type: Easing.OutCubic }
                    }
                    displaced: Transition {
                        NumberAnimation { properties: "x,y"; duration: Theme.med; easing.type: Easing.OutCubic }
                    }
                    // A new filter or search: the rows come in one after another.
                    populate: Transition {
                        id: populate
                        SequentialAnimation {
                            PauseAnimation { duration: Math.min(populate.ViewTransition.index, 10) * Theme.fast / 6 }
                            ParallelAnimation {
                                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
                                NumberAnimation { property: "y"; from: populate.ViewTransition.destination.y + 8; duration: Theme.med; easing.type: Easing.OutCubic }
                            }
                        }
                    }
                }

                WelcomeCard {
                    objectName: "welcomeCard"
                    anchors.centerIn: list
                    width: Math.min(480, parent.width - 32)
                    visible: list.count === 0 && root.app.allCount === 0 && root.app.welcome
                    app: root.app
                    onAddLink: addDialog.open()
                    onChangeFolder: downloadFolderPicker.open()
                }
                EmptyState {
                    objectName: "emptyList"
                    anchors.centerIn: list
                    width: parent.width - 48
                    visible: list.count === 0 && !(root.app.allCount === 0 && root.app.welcome)
                    readonly property var said: root.emptyWords()
                    iconName: said.icon
                    title: said.title
                    body: said.body
                    actionText: root.app.allCount === 0 ? qsTr("Add link") : ""
                    onAction: addDialog.open()
                }
            }
        }

        // While the sidebar floats over a cramped window, a click beside it closes it.
        MouseArea {
            anchors.fill: parent
            z: 1
            visible: root.cramped && root.sidebarOpen
            onClicked: root.sidebarOpen = false
        }
    }

    // Drag & drop: links from a browser (or any text with links in it) dropped anywhere on the
    // window open the Add dialog with them in. It lives in the overlay, so it covers the top
    // bar and the status bar too, and works while a dialog is open.
    DropArea {
        id: dropArea
        objectName: "dropArea"
        parent: Controls.Overlay.overlay
        anchors.fill: parent
        onEntered: drag => { drag.accepted = drag.hasUrls || drag.hasText }
        onDropped: drop => {
            root.app.drop(drop.hasUrls ? drop.urls.map(url => url.toString()) : [],
                          drop.hasText ? drop.text : "")
            drop.acceptProposedAction()
        }
    }
    Item {
        objectName: "dropHint"
        parent: Controls.Overlay.overlay
        anchors.fill: parent
        z: 1000
        opacity: dropArea.containsDrag ? 1 : 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }

        Rectangle {
            anchors.fill: parent
            color: Theme.color.bg
            opacity: 0.85
        }
        // A molten rim: a soft wide band under a crisp line, drawn rather than blurred.
        Rectangle {
            anchors.fill: parent
            anchors.margins: 10
            radius: 16
            color: "transparent"
            border.width: 6
            border.color: Theme.color.accent
            opacity: 0.18
        }
        Rectangle {
            anchors.fill: parent
            anchors.margins: 12
            radius: 14
            color: "transparent"
            border.width: 2
            border.color: Theme.color.accentText
        }
        // The words sit on their own card, so the rows under the scrim never show through them.
        Rectangle {
            objectName: "dropCard"
            anchors.centerIn: parent
            width: Math.min(520, parent.width - 64)
            height: dropWords.implicitHeight + 56
            radius: 16
            color: Theme.color.raised
            border.color: Theme.color.border
            scale: dropArea.containsDrag ? 1 : 0.96
            Behavior on scale { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }

        Column {
            id: dropWords
            anchors.centerIn: parent
            width: parent.width - 64
            spacing: 10
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                width: 64
                height: 64
                radius: 32
                color: Theme.color.sel
                border.color: Theme.color.accent
                Icon {
                    anchors.centerIn: parent
                    name: "download"
                    size: 28
                    color: Theme.color.accentText
                }
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: qsTr("Drop to download")
                color: Theme.color.text
                font.family: Theme.fontDisplay
                font.pixelSize: 22
                font.weight: Font.DemiBold
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                width: dropWords.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                text: qsTr("The links open in the Add dialog, so you can choose where they go.")
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 13
            }
        }
        }
    }

    // Toasts rise in the bottom right of the list's column, never across the inspector's edge.
    ToastStack {
        id: toasts
        objectName: "toastStack"
        // 12 px inside the list's box (which sits 14 px inside the column)
        width: Math.min(420, centre.width - 52)
        height: centre.height - 52
        x: centre.x + centre.width - width - 26
        y: centre.y + centre.height - height - 26
        z: 10
    }
}
