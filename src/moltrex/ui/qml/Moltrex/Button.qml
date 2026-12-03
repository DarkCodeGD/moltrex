// SPDX-License-Identifier: GPL-3.0-or-later
// Moltrex's button (docs/DESIGN.md, "Components"): primary, normal or ghost; small inside
// panels; square when it's only an icon. Presses shrink it to 97 %, the focus ring is ember.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.Button {
    id: control

    /// "primary" | "normal" | "ghost" | "danger"
    property string variant: "normal"
    property bool small: false
    property string iconName: ""
    /// Icon only: square, and `text` becomes the tooltip and the accessible name.
    property bool square: false

    // Disabled, every variant looks like a faded normal button (the row's opacity does the
    // fading): a primary would otherwise keep its dark onAccent text on the grey surface2
    // fill, next to unreadable, inside an orange border that still says "press me".
    readonly property color fg: !enabled ? Theme.color.text
        : variant === "primary" ? Theme.color.onAccent
        : variant === "ghost" ? (hovered ? Theme.color.text : Theme.color.text2)
        : variant === "danger" ? Theme.color.crimson
        : Theme.color.text

    readonly property color edge: !enabled ? Theme.color.border
        : variant === "primary" ? Theme.color.accent
        : variant === "danger" && hovered ? Theme.color.crimson
        : Theme.color.border

    implicitHeight: small ? 32 : 40
    implicitWidth: square ? implicitHeight
        : Math.max(implicitHeight, row.implicitWidth + (small ? 20 : 28))
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    font.family: Theme.fontBody
    font.pixelSize: small ? 12 : 13
    font.weight: variant === "primary" ? Font.DemiBold : Font.Medium

    Accessible.name: text

    scale: down ? 0.97 : 1
    Behavior on scale { NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic } }

    background: Rectangle {
        radius: 8
        color: {
            if (!control.enabled)
                return control.variant === "ghost" ? "transparent" : Theme.color.surface2
            switch (control.variant) {
            case "primary":
                return control.hovered ? Qt.lighter(Theme.color.accent, Theme.dark ? 1.12 : 0.9)
                                       : Theme.color.accent
            case "ghost":
                return control.hovered ? Theme.color.surface2 : "transparent"
            default:
                return control.hovered ? Theme.color.raised : Theme.color.surface2
            }
        }
        border.width: control.variant === "ghost" ? 0 : 1
        border.color: control.edge
        Behavior on color { ColorAnimation { duration: Theme.fast } }

        FocusRing { visible: control.visualFocus; radius: 10 }
    }

    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 8
            opacity: control.enabled ? 1 : 0.45
            Icon {
                anchors.verticalCenter: parent.verticalCenter
                name: control.iconName
                color: control.fg
                size: control.small ? 14 : 16
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                visible: !control.square && control.text !== ""
                text: control.text
                font: control.font
                color: control.fg
            }
        }
    }

    ToolTip {
        visible: control.square && control.hovered && control.text !== ""
        text: control.text
    }
}
