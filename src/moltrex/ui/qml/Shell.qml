// SPDX-License-Identifier: GPL-3.0-or-later
// What runs for the whole session: the tray icon, and the window, built the first time it's
// needed (D55). A login start that waits in the tray builds no window at all: creating one,
// even hidden, loads the GPU drivers (~70 MB), and nothing would be drawn. The first open
// builds it (~0.2 s, once); after that it's kept, so opening again is instant.
import QtQuick
import MoltrexTheme
import Moltrex

QtObject {
    id: shell

    required property QtObject app
    required property QtObject logins
    required property QtObject questions
    /// Settings → Browser's connection check (ui/browsers.py, D68).
    required property QtObject browsers
    required property var jobs
    required property var selected

    /// Started at login (--background): wait in the tray instead of opening, if there is one.
    property bool startHidden: false
    /// Whether there's a tray to wait in. null: ask the desktop (KDE has one, offscreen none);
    /// tests say.
    property var trayOverride: null
    readonly property bool hasTray: trayOverride == null ? tray.available : trayOverride  // None arrives as undefined

    /// Light or dark, as the settings say, for every window: the main one may not exist.
    readonly property Binding themeMode: Binding {
        target: Theme; property: "mode"; value: shell.app.themeMode
    }

    /// The size it had last time (geometry.py), for when it's built.
    property int windowWidth: 1360
    property int windowHeight: 820
    property bool windowMaximized: false

    /// The main window, once built (null until then).
    property var window: null
    readonly property bool windowShown: window !== null && window.visible && window.active
                                        && window.visibility !== Window.Minimized

    readonly property Tray tray: Tray {
        objectName: "tray"
        app: shell.app
        windowShown: shell.windowShown
        onShowRequested: shell.showWindow()
        onHideRequested: if (shell.window) shell.window.hide()
        onAddRequested: shell.showWindow().openAdd()
    }

    /// Build the window if it isn't yet, and bring it up in front. Returns it.
    function showWindow() {
        const fresh = window === null
        if (fresh) {
            const made = Qt.createComponent("Main.qml").createObject(shell, {
                app: shell.app, logins: shell.logins, browsers: shell.browsers,
                jobs: shell.jobs, selected: shell.selected,
                width: shell.windowWidth, height: shell.windowHeight
            })
            if (made === null)
                return null  // the reason is in the engine's warnings (and the log)
            made.hasTray = Qt.binding(() => shell.hasTray)
            window = made
        }
        window.bringForward()
        // Maximized only once it's up: asked before its first show, the platform forgets it
        // (and the window opened 1 px wide offscreen).
        if (fresh && shell.windowMaximized)
            window.showMaximized()
        return window
    }

    /// "Download with Moltrex?" (D57): a small window of its own, built the first time a
    /// browser download is asked about and kept after. Never part of the main window, which a
    /// login start may not have built at all.
    property var questionWindow: null
    readonly property Connections questionRequests: Connections {
        target: shell.questions
        function onChanged() {
            if (shell.questionWindow === null && shell.questions.current.key !== undefined)
                shell.questionWindow = Qt.createComponent("QuestionWindow.qml").createObject(shell, {
                    app: shell.app, questions: shell.questions
                })
        }
    }

    /// A second launch asks for the window (D35), whether or not it's built yet.
    readonly property Connections showRequests: Connections {
        target: shell.app
        function onShowRequested() { shell.showWindow() }
    }

    Component.onCompleted: {
        if (!startHidden || !hasTray)
            showWindow()  // an ordinary start, or nowhere to wait: never start invisible
    }
}
