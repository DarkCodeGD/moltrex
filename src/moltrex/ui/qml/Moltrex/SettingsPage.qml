// SPDX-License-Identifier: GPL-3.0-or-later
// Settings (D46, docs/DESIGN.md "Settings"): a section list on the left, the options on the
// right. Plain sections first, then the ones under "Advanced". Every change applies at once
// through the core (no OK or Apply), and every control shows what is saved: values come from
// `app.settingsValues`, bounds from `app.settingRules`, so the page and the core can't
// disagree. A section is a list of rows (`rows` below); one delegate draws any kind of row.
import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Dialogs
import MoltrexTheme

Rectangle {
    id: page

    required property QtObject app
    /// Browser → "Check browser connection" (ui/browsers.py, D68); null hides it.
    property QtObject browsers: null
    property string section: "downloads"
    /// Too narrow for the section list: a drop-down at the top picks the section instead.
    readonly property bool compact: width < 760
    /// Why the last folder choice was refused ("" = it wasn't).
    property string folderProblem: ""
    signal back()

    readonly property var values: app.settingsValues
    readonly property var defaults: app.settingsDefaults
    readonly property var rules: app.settingRules
    function value(s, k) { return values[s][k] }
    function isDefault(s, k) { return values[s][k] === defaults[s][k] }

    color: Theme.color.bg
    Behavior on color { ColorAnimation { duration: Theme.med } }

    Keys.onEscapePressed: page.back()
    // The desktop's proxy is read as its section opens: System Settings may have changed it.
    onSectionChanged: if (section === "network") app.refreshSystemProxy()
    onVisibleChanged: if (visible && section === "network") app.refreshSystemProxy()

    readonly property var sections: [
        { key: "downloads", label: qsTr("Downloads"), advanced: false },
        { key: "speed", label: qsTr("Speed"), advanced: false },
        { key: "behaviour", label: qsTr("Behaviour"), advanced: false },
        { key: "browser", label: qsTr("Browser"), advanced: false },
        { key: "files", label: qsTr("File types"), advanced: true },
        { key: "connections", label: qsTr("Connections"), advanced: true },
        { key: "network", label: qsTr("Network & proxy"), advanced: true },
        { key: "troubleshooting", label: qsTr("Troubleshooting"), advanced: true }
    ]
    readonly property var current: sections.find(s => s.key === section) || sections[0]

    /// What each section holds. `kind` picks the control; `s`/`k` name the option in
    /// settings.toml. The words are the page's own (golden rule 6), not the file's comments.
    readonly property var rows: ({
        downloads: [
            { kind: "folder", label: qsTr("Download folder"),
              help: qsTr("New downloads go here. Ones already added keep their folder.") },
            { kind: "switch", s: "downloads", k: "organise", label: qsTr("Sort into folders by type"),
              help: qsTr("Videos go into Videos, music into Music, and so on, inside the download folder.") },
            { kind: "number", s: "downloads", k: "max_simultaneous", label: qsTr("Downloads at the same time"),
              help: qsTr("The others wait their turn in “Up next”.") },
            { kind: "switch", s: "downloads", k: "start_paused", label: qsTr("Add new downloads paused"),
              help: qsTr("They wait until you press Resume. The Add dialog can still change it each time.") }
        ],
        speed: [
            { kind: "number", s: "speed", k: "limit_kib_per_s", unit: qsTr("KB/s"), zero: qsTr("No limit"),
              label: qsTr("Total speed limit"),
              help: qsTr("Shared by every download. Empty or 0 is no limit. It applies at once, even " +
                    "mid-download; a download's own limit is in its details.") }
        ],
        behaviour: [
            { kind: "autostart", label: qsTr("Start Moltrex when I log in"),
              help: qsTr("It starts in the tray, so downloads carry on without opening a window.") },
            { kind: "choice", s: "app", k: "close", label: qsTr("When I close the window"),
              help: qsTr("In the tray, Moltrex keeps downloading; click its icon to come back."),
              options: [{ value: "ask", text: qsTr("Ask me") },
                        { value: "tray", text: qsTr("Keep downloading in the tray") },
                        { value: "quit", text: qsTr("Quit Moltrex") }] },
            { kind: "switch", s: "app", k: "keep_awake",
              label: qsTr("Keep the computer awake while downloading"),
              help: qsTr("It won't go to sleep on its own until downloads stop. The screen still " +
                    "dims and locks as usual.") },
            { kind: "choice", s: "app", k: "theme", label: qsTr("Colours"),
              options: [{ value: "system", text: qsTr("Same as the desktop") },
                        { value: "dark", text: qsTr("Dark (Obsidian & Ember)") },
                        { value: "light", text: qsTr("Light (Ash)") }] }
        ],
        // The same rules as the extension's options page (D58, D63): saved here, followed by
        // every browser.
        browser: [
            { kind: "choice", s: "browser", k: "when", label: qsTr("When a download starts in the browser"),
              help: qsTr("Sites in the lists below go their own way whatever you pick here."),
              options: [{ value: "ask", text: qsTr("Ask me each time") },
                        { value: "take", text: qsTr("Download with Moltrex") },
                        { value: "leave", text: qsTr("Leave it to the browser") }] },
            { kind: "number", s: "browser", k: "min_size_kib", scale: 1024, unit: qsTr("MB"),
              label: qsTr("Skip small files"),
              help: qsTr("Files smaller than this stay in the browser: checksums, images, small PDFs. " +
                    "0 sends everything.") },
            { kind: "text", s: "browser", k: "skip_types", wide: true, placeholder: "pdf ics json",
              label: qsTr("Leave these types to the browser"),
              help: qsTr("File extensions, separated by spaces. Handy for calendar invites and " +
                    "documents you open straight away.") },
            { kind: "text", s: "browser", k: "always_sites", wide: true, placeholder: "example.org",
              label: qsTr("Always download with Moltrex from"),
              help: qsTr("Websites, separated by spaces. A site covers its subdomains too. " +
                    "“Do the same for this site” in the question adds to these lists.") },
            { kind: "text", s: "browser", k: "never_sites", wide: true, placeholder: "example.org",
              label: qsTr("Never download with Moltrex from"),
              help: qsTr("A site in both lists stays in the browser.") },
            { kind: "choice", s: "browser", k: "bypass_key", label: qsTr("Let the browser have one download"),
              help: qsTr("Hold this key while you click a link, and Moltrex stays out of it that once."),
              options: [{ value: "alt", text: qsTr("Alt") },
                        { value: "shift", text: qsTr("Shift") },
                        { value: "ctrl+alt", text: qsTr("Ctrl + Alt") },
                        { value: "none", text: qsTr("No key") }] },
            { kind: "switch", s: "browser", k: "context_menu",
              label: qsTr("“Download link with Moltrex” in the right-click menu"),
              help: qsTr("Works on any link, even when the rules above would leave it to the browser.") },
            { kind: "switch", s: "browser", k: "private_windows",
              label: qsTr("Catch downloads in private windows"),
              help: qsTr("Off: they stay in the browser, so Moltrex never sees a private window’s files " +
                    "or cookies. On, the browser must also allow the extension in private windows.") },
            { kind: "browsers", wide: true, label: qsTr("Browser connection"),
              help: qsTr("Which browsers can reach Moltrex. Checking also sets up any that can’t.") }
        ],
        files: page.app.categories.filter(c => c.key !== "other").map(c => (
            { kind: "text", s: "organise", k: c.key, label: c.label, wide: true,
              help: qsTr("Goes into %1.").arg(page.app.placeText(c.key)) })),
        connections: [
            { kind: "number", s: "connections", k: "per_download", label: qsTr("Connections per download"),
              help: qsTr("More can be faster. Downloads that start from now on use it.") },
            { kind: "number", s: "connections", k: "per_host", label: qsTr("Connections to one website"),
              help: qsTr("Across all downloads, so no website gets flooded. It applies at once.") },
            { kind: "number", s: "connections", k: "timeout_seconds", unit: qsTr("seconds"),
              label: qsTr("Give up on a silent connection after"), help: "" },
            { kind: "number", s: "connections", k: "retries",
              label: qsTr("Tries again after a dropped connection"),
              help: qsTr("This many times, before the download says it needs attention.") }
        ],
        network: [
            { kind: "choice", s: "proxy", k: "mode", label: qsTr("Proxy"),
              help: page.app.systemProxyText + " " + qsTr("Downloads that start afterwards use a change."),
              options: [{ value: "system", text: qsTr("Same as the desktop") },
                        { value: "none", text: qsTr("No proxy") },
                        { value: "manual", text: qsTr("This proxy") }] },
            { kind: "text", s: "proxy", k: "url", label: qsTr("Proxy address"),
              placeholder: "socks5://127.0.0.1:1080", onlyWhen: ["proxy", "mode", "manual"],
              help: qsTr("http://, https://, socks5:// or socks4://, with the port.") },
            { kind: "text", s: "advanced", k: "user_agent", label: qsTr("User agent"),
              placeholder: qsTr("Moltrex's own"),
              help: qsTr("What Moltrex tells websites it is. Leave it empty unless a website needs " +
                    "something else.") }
        ],
        troubleshooting: [
            { kind: "switch", s: "advanced", k: "debug_logging", label: qsTr("Detailed logs"),
              help: qsTr("Takes effect the next time Moltrex starts. Passwords and cookies are never " +
                    "written down.") },
            { kind: "folders", label: qsTr("Moltrex's files"),
              help: qsTr("The settings file is plain text you can edit while Moltrex is closed.") }
        ]
    })

    FolderDialog {
        id: folderPicker
        title: qsTr("Choose where downloads go")
        onAccepted: page.folderProblem = page.app.setDownloadFolder(selectedFolder.toString())
    }

    // --- the section list -----------------------------------------------------------------
    Rectangle {
        id: nav
        width: 224
        height: parent.height
        visible: !page.compact
        color: Theme.color.surface
        Behavior on color { ColorAnimation { duration: Theme.med } }
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Theme.color.border }

        Column {
            x: 10
            y: 14
            width: nav.width - 21
            spacing: 2
            Button {
                objectName: "settingsBack"
                small: true
                variant: "ghost"
                iconName: "back"
                text: qsTr("Downloads")
                onClicked: page.back()
            }
            SectionLabel { x: 10; text: qsTr("Settings"); topPadding: 14; bottomPadding: 6 }
            Repeater {
                model: page.sections.filter(s => !s.advanced)
                NavItem {
                    required property var modelData
                    objectName: "settings_" + modelData.key
                    width: parent.width
                    text: modelData.label
                    showCount: false
                    current: page.section === modelData.key
                    onClicked: page.section = modelData.key
                }
            }
            SectionLabel { x: 10; text: qsTr("Advanced"); topPadding: 18; bottomPadding: 6 }
            Repeater {
                model: page.sections.filter(s => s.advanced)
                NavItem {
                    required property var modelData
                    objectName: "settings_" + modelData.key
                    width: parent.width
                    text: modelData.label
                    showCount: false
                    current: page.section === modelData.key
                    onClicked: page.section = modelData.key
                }
            }
        }
    }

    // --- the options ----------------------------------------------------------------------
    Flickable {
        id: content
        objectName: "settingsContent"
        x: page.compact ? 0 : nav.width
        width: parent.width - x
        height: parent.height
        contentHeight: body.implicitHeight + 48
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }

        Column {
            id: body
            x: page.compact ? 16 : 36
            y: 24
            width: Math.min(760, content.width - 2 * x)
            spacing: 4

            // Narrow: back, and the sections as a drop-down.
            Row {
                visible: page.compact
                spacing: 8
                bottomPadding: 12
                Button {
                    objectName: "settingsBackCompact"
                    square: true
                    variant: "ghost"
                    iconName: "back"
                    text: qsTr("Back to downloads")
                    onClicked: page.back()
                }
                Select {
                    id: sectionSelect
                    objectName: "settingsSection"
                    width: Math.min(280, body.width - 56)
                    model: page.sections.map(s => ({ text: s.advanced ? qsTr("Advanced: %1").arg(s.label) : s.label,
                                                     value: s.key }))
                    Component.onCompleted: currentIndex = indexOfValue(page.section)
                    Connections {
                        target: page
                        function onSectionChanged() { sectionSelect.currentIndex = sectionSelect.indexOfValue(page.section) }
                    }
                    onActivated: index => page.section = valueAt(index)
                }
            }

            Text {
                objectName: "settingsTitle"
                width: parent.width
                wrapMode: Text.Wrap
                text: page.current.label
                color: Theme.color.text
                font.family: Theme.fontDisplay
                font.pixelSize: 22
                font.weight: Font.DemiBold
            }
            Text {
                width: parent.width
                visible: page.current.advanced || page.section === "browser"
                wrapMode: Text.Wrap
                text: page.section === "files"
                    ? qsTr("Finished files are sorted by their extension, the part after the last dot. "
                           + "Separate extensions with spaces.")
                    : page.section === "browser"
                    ? qsTr("Which downloads the browser hands to Moltrex. The Moltrex extension’s own "
                           + "options show these same rules, in every browser.")
                    : qsTr("Most people never need to change these.")
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 13
                bottomPadding: 4
            }

            Repeater {
                model: (page.rows[page.section] || []).filter(
                    r => (r.kind !== "autostart" || page.app.autostartSupported)
                         && (r.kind !== "browsers" || (page.browsers !== null && page.browsers.available)))

                SettingRow {
                    id: row
                    required property var modelData
                    readonly property string kind: modelData.kind
                    readonly property string s: modelData.s || ""
                    readonly property string k: modelData.k || ""
                    property string ownProblem: ""

                    objectName: "row_" + (s ? s + "_" + k : kind)
                    width: body.width
                    block: modelData.wide === true
                    label: modelData.label
                    help: modelData.help || ""
                    problem: kind === "folder" ? page.folderProblem : ownProblem
                    visible: !modelData.onlyWhen
                        || page.value(modelData.onlyWhen[0], modelData.onlyWhen[1]) === modelData.onlyWhen[2]
                    changed: kind === "folder" ? page.value("downloads", "folder") !== ""
                        : kind === "autostart" ? page.app.autostartOn
                        : kind === "folders" || kind === "browsers" ? false
                        : !page.isDefault(s, k)
                    onReset: {
                        if (kind === "folder")
                            page.folderProblem = page.app.setDownloadFolder("")
                        else if (kind === "autostart")
                            page.app.setAutostart(false)
                        else
                            ownProblem = page.app.setSetting(s, k, page.defaults[s][k])
                    }

                    function commit(v) { row.ownProblem = page.app.setSetting(row.s, row.k, v) }

                    Loader {
                        sourceComponent: ({ switch: switchControl, autostart: autostartControl,
                                            number: numberControl, text: textControl,
                                            choice: choiceControl, folder: folderControl,
                                            folders: foldersControl, browsers: browsersControl })[row.kind]
                    }

                    Component {
                        id: switchControl
                        Switch {
                            objectName: "set_" + row.s + "_" + row.k
                            text: row.label
                            checked: page.value(row.s, row.k)
                            onClicked: row.commit(!checked)
                        }
                    }
                    Component {
                        id: autostartControl
                        Switch {
                            objectName: "set_autostart"
                            text: row.label
                            checked: page.app.autostartOn
                            onClicked: page.app.setAutostart(!checked)
                        }
                    }
                    Component {
                        id: numberControl
                        // The unit sits inside the field, so every number field lines up.
                        TextField {
                            id: number
                            objectName: "set_" + row.s + "_" + row.k
                            readonly property var saved: page.value(row.s, row.k)
                            /// Stored in one unit, shown in a bigger one: KiB as MB (`scale` 1024),
                            /// with up to two decimals, as the extension's options show it.
                            readonly property int scale: row.modelData.scale || 1
                            width: 140
                            rightPadding: unit.text !== "" ? unit.implicitWidth + 20 : 12
                            placeholderText: row.modelData.zero || ""
                            inputMethodHints: scale > 1 ? Qt.ImhFormattedNumbersOnly : Qt.ImhDigitsOnly
                            validator: RegularExpressionValidator {
                                regularExpression: number.scale > 1 ? /\d{0,6}([.,]\d{0,2})?/ : /\d{0,9}/
                            }
                            Accessible.name: row.label
                            function shown(v) {
                                if (v === 0 && row.modelData.zero)
                                    return ""
                                const n = v / scale
                                return Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100)
                            }
                            function typed() {
                                return Math.round(parseFloat(text.replace(",", ".")) * scale)
                            }
                            Component.onCompleted: text = shown(saved)
                            onSavedChanged: if (!activeFocus) text = shown(saved)
                            onEditingFinished: {
                                if (text === "" && !row.modelData.zero) {
                                    text = shown(saved)  // emptied: nothing to save
                                    row.ownProblem = ""
                                } else {
                                    row.commit(text === "" ? 0 : typed())
                                }
                            }
                            onActiveFocusChanged: {
                                if (!activeFocus && row.ownProblem === "")
                                    text = shown(saved)
                            }
                            Text {
                                id: unit
                                objectName: "unit"
                                anchors.right: parent.right
                                anchors.rightMargin: 12
                                anchors.verticalCenter: parent.verticalCenter
                                text: row.modelData.unit || ""
                                visible: number.text !== "" || !row.modelData.zero  // not "No limit KB/s"
                                color: Theme.color.text2
                                font.family: Theme.fontBody
                                font.pixelSize: 12
                            }
                        }
                    }
                    Component {
                        id: textControl
                        TextField {
                            objectName: "set_" + row.s + "_" + row.k
                            readonly property var saved: page.value(row.s, row.k)
                            width: row.modelData.wide ? body.width - 40 : 260
                            placeholderText: row.modelData.placeholder || ""
                            Accessible.name: row.label
                            // Showing a saved value starts at its beginning, not its end.
                            function show() { text = saved; cursorPosition = 0 }
                            Component.onCompleted: show()
                            onSavedChanged: if (!activeFocus) show()
                            onEditingFinished: row.commit(text.trim())
                            onActiveFocusChanged: {
                                if (!activeFocus && row.ownProblem === "")
                                    show()
                            }
                        }
                    }
                    Component {
                        id: choiceControl
                        Select {
                            id: choice
                            objectName: "set_" + row.s + "_" + row.k
                            readonly property var saved: page.value(row.s, row.k)
                            width: 260
                            model: row.modelData.options
                            Component.onCompleted: currentIndex = indexOfValue(saved)
                            onSavedChanged: currentIndex = indexOfValue(saved)
                            onActivated: index => row.commit(valueAt(index))
                        }
                    }
                    Component {
                        id: folderControl
                        Row {
                            spacing: 10
                            Text {
                                objectName: "downloadFolderText"
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.min(implicitWidth, Math.max(120, body.width * 0.3))
                                elide: Text.ElideMiddle
                                text: page.app.downloadFolderText
                                color: Theme.color.text
                                font.family: Theme.fontBody
                                font.pixelSize: 13
                            }
                            Button {
                                objectName: "changeDownloadFolder"
                                small: true
                                iconName: "folder"
                                text: qsTr("Change…")
                                onClicked: folderPicker.open()
                            }
                        }
                    }
                    Component {
                        id: browsersControl
                        // "Check browser connection": a line per browser, then what it means.
                        Column {
                            width: body.width - 40
                            spacing: 10
                            Button {
                                objectName: "checkBrowsers"
                                small: true
                                iconName: "retry"
                                enabled: !page.browsers.busy
                                text: page.browsers.busy ? qsTr("Checking…") : qsTr("Check browser connection")
                                onClicked: page.browsers.check()
                            }
                            Repeater {
                                model: page.browsers.lines
                                Row {
                                    required property var modelData
                                    objectName: "browserLine_" + modelData.key
                                    width: parent.width
                                    spacing: 12
                                    Text {
                                        width: Math.min(160, parent.width * 0.35)
                                        elide: Text.ElideRight
                                        text: modelData.name
                                        color: Theme.color.text
                                        font.family: Theme.fontBody
                                        font.pixelSize: 13
                                        font.weight: Font.Medium
                                    }
                                    Text {
                                        objectName: "browserState"
                                        width: parent.width - Math.min(160, parent.width * 0.35) - 12
                                        wrapMode: Text.Wrap
                                        text: modelData.text
                                        color: modelData.tone === "problem" ? Theme.color.crimson
                                             : modelData.tone === "connected" ? Theme.color.accentText
                                             : Theme.color.text2
                                        font.family: Theme.fontBody
                                        font.pixelSize: 13
                                    }
                                }
                            }
                            Text {
                                objectName: "browserSummary"
                                width: parent.width
                                visible: page.browsers.checked
                                wrapMode: Text.Wrap
                                text: page.browsers.summary
                                color: Theme.color.text2
                                font.family: Theme.fontBody
                                font.pixelSize: 12
                                lineHeight: 1.15
                            }
                        }
                    }
                    Component {
                        id: foldersControl
                        Row {
                            spacing: 8
                            Button {
                                objectName: "openSettingsFolder"
                                small: true
                                iconName: "folder"
                                text: qsTr("Settings")
                                onClicked: Qt.openUrlExternally(page.app.configFolderUrl)
                            }
                            Button {
                                objectName: "openLogFolder"
                                small: true
                                iconName: "folder"
                                text: qsTr("Logs")
                                onClicked: Qt.openUrlExternally(page.app.logFolderUrl)
                            }
                        }
                    }
                }
            }
        }
    }
}
