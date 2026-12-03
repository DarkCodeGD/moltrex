// SPDX-License-Identifier: GPL-3.0-or-later
// Everything about the selected download, and what can be done with it (docs/DESIGN.md,
// "Layout"). It's the delegate of a one-row filter, so every value here is a live model role:
// progress keeps moving while you look at it.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

Flickable {
    id: inspector

    required property string jobId
    required property string name
    required property string stateKey
    required property string statusText
    required property real fraction
    required property string doneText
    required property string percentText
    required property string speedText
    required property string etaText
    required property string host
    required property string url
    required property string folder
    required property real addedAt
    required property string errorMessage
    required property string errorAction
    required property string errorDetail
    required property string fixKey
    required property string fixLabel
    required property bool fixReady
    required property bool retryToo
    required property int speedLimit
    required property int queueAhead  // waiting downloads that start first; -1: not waiting
    required property int queueBehind
    required property bool canPause
    required property bool canResume
    required property bool canCancel
    required property string fileUrl
    required property string folderUrl

    property QtObject app
    /// Room kept free at the top right for something laid over the panel (the narrow
    /// layout's close button), so the name never runs under it.
    property real topRightInset: 0
    signal chooseFolder(string jobId)
    signal proxySettings()
    signal signIn(string jobId)

    contentHeight: column.implicitHeight + 40
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    // A new selection slides in (docs/DESIGN.md: "inspector content", med).
    opacity: 0
    Component.onCompleted: appear.start()
    ParallelAnimation {
        id: appear
        NumberAnimation { target: inspector; property: "opacity"; from: 0; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
        NumberAnimation { target: column; property: "x"; from: 26; to: 18; duration: Theme.med; easing.type: Easing.OutCubic }
    }

    function fix() {
        switch (fixKey) {
        case "retry": app.resume(jobId); break
        case "restart": app.restart(jobId); break
        case "open_in_browser": Qt.openUrlExternally(url); break
        case "choose_folder": inspector.chooseFolder(jobId); break
        case "proxy_settings": inspector.proxySettings(); break
        case "enter_password": inspector.signIn(jobId); break
        case "report_bug": app.copyBugReport(jobId); break
        }
    }

    Column {
        id: column
        x: 18
        y: 18
        width: inspector.width - 36
        spacing: 20

        // --- what and how it's doing ---------------------------------------------------
        Column {
            width: parent.width
            spacing: 8
            Text {
                objectName: "inspectorName"
                width: parent.width - inspector.topRightInset
                text: inspector.name
                wrapMode: Text.WrapAnywhere
                maximumLineCount: 3
                elide: Text.ElideRight
                color: Theme.color.text
                font.family: Theme.fontDisplay
                font.pixelSize: 17
                font.weight: Font.DemiBold
            }
            StatusLabel { kind: inspector.stateKey; text: inspector.statusText }
        }

        ErrorCard {
            width: parent.width
            visible: inspector.stateKey === "failed"
            message: inspector.errorMessage
            action: inspector.errorAction
            detail: inspector.errorDetail
            fixLabel: inspector.fixLabel
            fixReady: inspector.fixReady
            retryToo: inspector.retryToo
            onFix: inspector.fix()
            onRetry: app.resume(inspector.jobId)
        }

        Column {
            width: parent.width
            spacing: 8
            MoltenBar {
                width: parent.width
                height: 8
                value: inspector.fraction
                kind: inspector.stateKey
            }
            Text {
                width: parent.width
                visible: text !== ""
                text: [inspector.doneText, inspector.percentText].filter(s => s).join(" · ")
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
                font.features: { "tnum": 1 }
            }
            Text {
                objectName: "queuePlace"
                visible: inspector.queueAhead >= 0
                text: inspector.queueAhead === 0 ? qsTr("Next in line: it starts when a download finishes")
                      : inspector.queueAhead === 1 ? qsTr("1 download will start before it")
                      : qsTr("%n downloads will start before it", "", inspector.queueAhead)
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
                font.features: { "tnum": 1 }
            }
            Text {
                visible: inspector.speedText !== ""
                text: inspector.etaText ? qsTr("%1 · about %2 left").arg(inspector.speedText).arg(inspector.etaText)
                                    : inspector.speedText
                color: Theme.color.accentText
                font.family: Theme.fontBody
                font.pixelSize: 13
                font.weight: Font.Medium
                font.features: { "tnum": 1 }
            }
        }

        // --- actions -------------------------------------------------------------------
        Flow {
            width: parent.width
            spacing: 8
            Button {
                visible: inspector.fileUrl !== ""
                small: true
                variant: "primary"
                iconName: "open"
                text: qsTr("Open")
                onClicked: Qt.openUrlExternally(inspector.fileUrl)
            }
            Button {
                visible: inspector.folderUrl !== ""
                small: true
                iconName: "folder"
                text: qsTr("Open folder")
                onClicked: Qt.openUrlExternally(inspector.folderUrl)
            }
            Button {
                objectName: "pauseButton"
                visible: inspector.canPause
                small: true
                iconName: "pause"
                text: qsTr("Pause")
                onClicked: inspector.app.pause(inspector.jobId)
            }
            Button {
                objectName: "resumeButton"
                visible: inspector.canResume
                small: true
                variant: "primary"
                iconName: "resume"
                text: qsTr("Resume")
                onClicked: inspector.app.resume(inspector.jobId)
            }
            // The waiting line's order (only a waiting download has a place in it).
            Button {
                objectName: "startNextButton"
                visible: inspector.queueAhead > 0
                small: true
                iconName: "first"
                text: qsTr("Start next")
                onClicked: inspector.app.startNext(inspector.jobId)
            }
            Button {
                objectName: "moveUpButton"
                visible: inspector.queueAhead + inspector.queueBehind > 0
                enabled: inspector.queueAhead > 0
                small: true
                square: true
                iconName: "up"
                text: qsTr("Move up in line (Ctrl+Up)")
                onClicked: inspector.app.moveUp(inspector.jobId)
            }
            Button {
                objectName: "moveDownButton"
                visible: inspector.queueAhead + inspector.queueBehind > 0
                enabled: inspector.queueBehind > 0
                small: true
                square: true
                iconName: "down"
                text: qsTr("Move down in line (Ctrl+Down)")
                onClicked: inspector.app.moveDown(inspector.jobId)
            }
            Button {
                visible: inspector.canCancel && inspector.stateKey !== "queued" && inspector.fixKey !== "restart"
                small: true
                iconName: "retry"
                text: qsTr("Start over")
                onClicked: inspector.app.restart(inspector.jobId)
            }
            Button {
                id: cancelButton
                objectName: "cancelButton"
                // Cancelling deletes what's downloaded so far: the first click asks, the second
                // does it. No dialog for a mistake that costs only a re-download.
                property bool armed: false
                visible: inspector.canCancel
                small: true
                variant: armed ? "danger" : "ghost"
                iconName: "cancel"
                text: armed ? qsTr("Click again to cancel") : qsTr("Cancel download")
                onClicked: {
                    if (armed) {
                        armed = false
                        inspector.app.cancel(inspector.jobId)
                    } else {
                        armed = true
                        disarm.restart()
                    }
                }
                Timer { id: disarm; interval: 4000; onTriggered: cancelButton.armed = false }
            }
            Button {
                objectName: "removeButton"
                visible: !inspector.canCancel
                small: true
                variant: "ghost"
                iconName: "cancel"
                text: qsTr("Remove from list")
                onClicked: inspector.app.remove(inspector.jobId)
            }
            Button {
                id: trashButton
                objectName: "trashButton"
                // The file goes too (to the Trash, so it can come back): asked twice, like Cancel.
                property bool armed: false
                visible: inspector.fileUrl !== ""
                small: true
                variant: armed ? "danger" : "ghost"
                iconName: "trash"
                text: armed ? qsTr("Click again to move it to the Trash") : qsTr("Move file to Trash")
                onClicked: {
                    if (armed) {
                        armed = false
                        inspector.app.trashFile(inspector.jobId)
                    } else {
                        armed = true
                        disarmTrash.restart()
                    }
                }
                Timer { id: disarmTrash; interval: 4000; onTriggered: trashButton.armed = false }
            }
        }

        // --- details -------------------------------------------------------------------
        Column {
            width: parent.width
            spacing: 10
            SectionLabel { text: qsTr("Details") }
            Grid {
                width: parent.width
                columns: 2
                columnSpacing: 12
                rowSpacing: 8

                component Key: Text {
                    width: 92
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
                component Value: Text {
                    width: column.width - 104
                    elide: Text.ElideMiddle
                    color: Theme.color.text
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }

                Key { text: qsTr("From") }
                Value { text: inspector.host || inspector.url }
                Key { text: qsTr("Saved to") }
                Value { text: inspector.folder || qsTr("Your download folder") }
                Key { text: qsTr("Added") }
                Value { text: Qt.locale().toString(new Date(inspector.addedAt * 1000), Locale.ShortFormat) }
                Key { text: qsTr("Link") }
                Value { text: inspector.url }
            }
        }

        // --- its own speed limit (D39) -----------------------------------------------------
        Column {
            width: parent.width
            spacing: 8
            visible: inspector.canCancel
            SectionLabel { text: qsTr("Speed limit") }
            Row {
                spacing: 8
                TextField {
                    id: limitField
                    objectName: "limitField"
                    width: 120
                    height: 36
                    placeholderText: qsTr("No limit")
                    text: inspector.speedLimit > 0 ? inspector.speedLimit : ""
                    inputMethodHints: Qt.ImhDigitsOnly
                    validator: IntValidator { bottom: 0; top: 10000000 }
                    onEditingFinished: {
                        const kib = parseInt(text || "0")
                        if (kib !== inspector.speedLimit)
                            inspector.app.setSpeedLimit(inspector.jobId, kib)
                    }
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: qsTr("KB/s")
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
            }
            Text {
                width: parent.width
                text: qsTr("Empty or 0: no limit of its own. It applies at once, even mid-download.")
                wrapMode: Text.Wrap
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
        }
    }
}
