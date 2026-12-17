// SPDX-License-Identifier: GPL-3.0-or-later
// "Download with Moltrex?" (D57, docs/DESIGN.md "The browser"): a small window of Moltrex's
// own, asked while the browser's copy waits paused. One question at a time from
// ui/questions.py; Enter downloads with Moltrex, Esc (or ×) lets the browser have it. The tick
// box turns the answer into an Always or Never rule for the site (D58).
import QtQuick
import MoltrexTheme
import Moltrex

Window {
    id: root

    required property QtObject app
    required property QtObject questions

    readonly property var question: questions.current
    readonly property bool asking: question.key !== undefined

    title: qsTr("Moltrex")
    flags: Qt.Dialog
    color: Theme.color.raised
    width: 540
    minimumWidth: 540
    maximumWidth: 540
    visible: false

    /// Exactly as tall as what it says. Assigned, never bound: changing the limits makes the
    /// platform resize the window, which writes `height` and would silently drop a binding.
    readonly property int fitHeight: body.implicitHeight + 2 * body.y
    onFitHeightChanged: fit()
    function fit() {
        // Widen the limits before narrowing them, so they never squeeze the current size.
        if (fitHeight > maximumHeight) {
            maximumHeight = fitHeight
            minimumHeight = fitHeight
        } else {
            minimumHeight = fitHeight
            maximumHeight = fitHeight
        }
        height = fitHeight
    }
    Behavior on color { ColorAnimation { duration: Theme.med } }

    /// The question the choices below belong to. `current` also changes when another one
    /// queues up behind it (its "waiting" count): that must not undo what the user chose.
    property string shownKey: ""

    onAskingChanged: if (!asking) { shownKey = ""; hide() }
    onQuestionChanged: {
        // `asking` may not have caught up yet: bindings update in no promised order.
        if (question.key === undefined || question.key === shownKey)
            return
        shownKey = question.key
        // A new question starts fresh: sorted by type, no rule, Enter downloads.
        remember.checked = false
        savePlace.choose("")
        show()
        raise()
        requestActivate()
        downloadButton.forceActiveFocus()
    }
    Component.onCompleted: {
        fit()
        if (asking)
            questionChanged()  // built for the first question
    }

    // The window's ×: the browser keeps it, and no rule is made even with the box ticked
    // (backing out, D64). The next question, if any, takes its place.
    onClosing: close => {
        close.accepted = false
        if (asking)
            root.questions.dismiss()
    }

    function download() {
        root.questions.download(savePlace.place, savePlace.folderUrl, remember.checked)
    }

    Column {
        id: body
        objectName: "questionBody"
        x: 24
        y: 22
        width: root.width - 2 * x
        spacing: 14
        focus: true

        Keys.onReturnPressed: root.download()
        Keys.onEnterPressed: root.download()
        Keys.onEscapePressed: root.questions.dismiss()  // like the ×: no rule

        Column {
            width: parent.width
            spacing: 4
            Item {
                width: parent.width
                height: title.height
                Text {
                    id: title
                    text: qsTr("Download with Moltrex?")
                    color: Theme.color.text
                    font.family: Theme.fontDisplay
                    font.pixelSize: 18
                    font.weight: Font.DemiBold
                }
                // More caught downloads behind this one: up here, where there's room for it.
                Text {
                    objectName: "questionWaiting"
                    anchors.right: parent.right
                    anchors.baseline: title.baseline
                    visible: (root.question.waiting ?? 0) > 0
                    text: qsTr("%n more waiting", "", root.question.waiting ?? 0)
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
            }
            Text {
                objectName: "questionIntro"
                width: parent.width
                wrapMode: Text.Wrap
                text: root.question.intro ?? ""
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 13
            }
        }

        // --- the file -------------------------------------------------------------------------
        Row {
            width: parent.width
            spacing: 12
            TypeBadge {
                id: badge
                anchors.verticalCenter: parent.verticalCenter
                implicitWidth: 40
                implicitHeight: 40
                text: root.question.badge ?? ""
            }
            Column {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - badge.width - parent.spacing
                spacing: 3
                Text {
                    objectName: "questionName"
                    width: parent.width
                    elide: Text.ElideMiddle  // keeps the version and the extension in view
                    text: root.question.name ?? ""
                    color: Theme.color.text
                    font.family: Theme.fontBody
                    font.pixelSize: 14
                    font.weight: Font.Medium
                }
                Text {
                    objectName: "questionDetail"
                    text: root.question.detail ?? ""
                    color: Theme.color.text2
                    font.family: Theme.fontBody
                    font.pixelSize: 12
                }
            }
        }

        // --- where it goes ----------------------------------------------------------------------
        SavePlace {
            id: savePlace
            objectName: "savePlaceQuestion"
            width: parent.width
            app: root.app
            folderTitle: qsTr("Choose where this download goes")
            readonly property var where: root.asking
                ? root.app.destination(root.question.name, place, folderUrl, root.question.size)
                : ({ text: "", warning: false })
            hint: where.text
            hintWarning: where.warning
        }

        CheckBox {
            id: remember
            objectName: "rememberBox"
            width: parent.width
            text: qsTr("Do the same for %1 from now on").arg(root.question.ruleSite ?? "")
            visible: (root.question.ruleSite ?? "") !== ""
        }

        // --- the answer ----------------------------------------------------------------------------
        Item {
            width: parent.width
            height: answers.height
            Row {
                id: answers
                anchors.right: parent.right
                spacing: 8
                Button {
                    objectName: "letBrowserButton"
                    variant: "ghost"
                    text: qsTr("Let the browser download it")
                    onClicked: root.questions.letBrowser(remember.checked)
                }
                Button {
                    id: downloadButton
                    objectName: "downloadButton"
                    variant: "primary"
                    iconName: "download"
                    text: qsTr("Download with Moltrex")
                    onClicked: root.download()
                }
            }
        }
    }
}
