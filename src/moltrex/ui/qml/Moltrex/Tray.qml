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

    /// Asks the window to come forward (and maybe open the Add dialog): Main.qml answers.
    signal showRequested()
    signal addRequested()
    signal hideRequested()
    /// Whether a left click should hide (the window is up and in front) or show it.
    property bool windowShown: false

    visible: available
    icon.source: Qt.resolvedUrl("images/tray.svg")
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
            text: "Show Moltrex"
            onTriggered: tray.showRequested()
        }
        Platform.MenuItem {
            objectName: "trayAdd"
            text: "Add link…"
            onTriggered: tray.addRequested()
        }
        Platform.MenuSeparator {}
        Platform.MenuItem {
            objectName: "trayResumeAll"
            text: "Resume all"
            enabled: tray.app.pausedCount > 0
            onTriggered: tray.app.resumeAll()
        }
        Platform.MenuItem {
            objectName: "trayPauseAll"
            text: "Pause all"
            enabled: tray.app.activeCount + tray.app.queuedCount > 0
            onTriggered: tray.app.pauseAll()
        }
        Platform.MenuSeparator {}
        Platform.MenuItem {
            objectName: "trayQuit"
            text: "Quit Moltrex"
            onTriggered: tray.app.quitApp()
        }
    }
}
