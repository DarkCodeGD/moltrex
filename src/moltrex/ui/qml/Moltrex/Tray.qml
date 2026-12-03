// SPDX-License-Identifier: GPL-3.0-or-later
// The tray icon (D44): a left click shows or hides the window, the menu has the everyday
// actions, and the tooltip says how things stand. On KDE it's a StatusNotifierItem through
// Qt.labs.platform (no QtWidgets needed). Where there's no tray (`available` is false), the
// window never hides, so Moltrex can't get lost. Trays take no drops (the spec has no such
// call): drops go to the window.
import QtQuick
import Qt.labs.platform as Platform

Platform.SystemTrayIcon {
    id: tray

    required property QtObject app

    /// Asks the window to come forward (and maybe open the Add dialog): Shell.qml answers,
    /// building the window first if it isn't yet (D55).
    signal showRequested()
    signal addRequested()
    signal hideRequested()
    /// Whether a left click should hide (the window is up and in front) or show it.
    property bool windowShown: false

    visible: available
    // The colour mark, not a one-colour one (D48): Qt hands the panel a finished picture, so a
    // one-colour icon couldn't follow a dark or light panel and could vanish into it.
    readonly property url iconFile: Qt.resolvedUrl("images/moltrex-small.svg")
    icon.source: iconFile
    tooltip: app.summary + (app.activeCount > 0 ? " · " + app.totalSpeedText : "")

    onActivated: reason => {
        if (reason === Platform.SystemTrayIcon.Trigger)
            toggle()
    }
    function toggle() {
        if (windowShown)
            hideRequested()
        else
            showRequested()
    }

    menu: Platform.Menu {
        Platform.MenuItem {
            objectName: "trayShow"
            text: qsTr("Show Moltrex")
            onTriggered: tray.showRequested()
        }
        Platform.MenuItem {
            objectName: "trayAdd"
            text: qsTr("Add link…")
            onTriggered: tray.addRequested()
        }
        Platform.MenuSeparator {}
        Platform.MenuItem {
            objectName: "trayResumeAll"
            text: qsTr("Resume all")
            enabled: tray.app.pausedCount > 0
            onTriggered: tray.app.resumeAll()
        }
        Platform.MenuItem {
            objectName: "trayPauseAll"
            text: qsTr("Pause all")
            enabled: tray.app.activeCount + tray.app.queuedCount > 0
            onTriggered: tray.app.pauseAll()
        }
        Platform.MenuSeparator {}
        Platform.MenuItem {
            objectName: "trayQuit"
            text: qsTr("Quit Moltrex")
            onTriggered: tray.app.quitApp()
        }
    }
}
