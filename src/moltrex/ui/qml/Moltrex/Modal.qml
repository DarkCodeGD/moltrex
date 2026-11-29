// SPDX-License-Identifier: GPL-3.0-or-later
// The frame every dialog shares: centred over a dimmed window, a raised card, one ease-out in
// and a quicker fade out. A dialog sets `contentItem` and its width.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.Popup {
    id: popup

    modal: true
    focus: true
    anchors.centerIn: T.Overlay.overlay
    width: Math.min(560, (T.Overlay.overlay ? T.Overlay.overlay.width : 560) - 32)
    // Templates leave a popup's size to the style, and we are the style: without this the
    // popup is 0 px tall (no background, content spilling out of the middle of the window).
    implicitHeight: implicitContentHeight + topPadding + bottomPadding
    padding: 22
    closePolicy: T.Popup.CloseOnEscape | T.Popup.CloseOnPressOutside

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
}
