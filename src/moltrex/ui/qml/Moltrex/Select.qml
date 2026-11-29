// SPDX-License-Identifier: GPL-3.0-or-later
// A drop-down choice (the Add dialog's "Save to"). The model is a list of { text, value }; the
// list drops down with the same ease-out as everything else, and the picked entry is ember.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.ComboBox {
    id: control

    implicitHeight: 40
    implicitWidth: 240
    leftPadding: 12
    rightPadding: 36
    textRole: "text"
    valueRole: "value"
    hoverEnabled: true
    font.family: Theme.fontBody
    font.pixelSize: 13
    Accessible.name: displayText

    background: Rectangle {
        radius: 8
        color: Theme.color.bg
        border.width: 1
        border.color: control.activeFocus || control.popup.visible ? Theme.color.accentText
            : control.hovered ? Theme.color.text2 : Theme.color.border
        Behavior on border.color { ColorAnimation { duration: Theme.fast } }
        FocusRing { visible: control.visualFocus; radius: 10 }
    }

    contentItem: Text {
        text: control.displayText
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        color: Theme.color.text
        font: control.font
    }

    indicator: Icon {
        x: control.width - width - 12
        anchors.verticalCenter: parent.verticalCenter
        name: "chevronDown"
        color: Theme.color.text2
        rotation: control.popup.visible ? 180 : 0
        Behavior on rotation { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }
    }

    delegate: T.ItemDelegate {
        id: option
        required property var modelData
        required property int index
        width: ListView.view.width
        implicitHeight: 34
        leftPadding: 10
        rightPadding: 10
        hoverEnabled: true
        highlighted: control.highlightedIndex === index
        Accessible.name: modelData.text

        background: Rectangle {
            radius: 6
            color: option.highlighted ? Theme.color.surface2 : "transparent"
            Behavior on color { ColorAnimation { duration: Theme.fast } }
        }
        contentItem: Text {
            text: option.modelData.text
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            color: control.currentIndex === option.index ? Theme.color.accentText : Theme.color.text
            font.family: Theme.fontBody
            font.pixelSize: 13
            font.weight: control.currentIndex === option.index ? Font.DemiBold : Font.Normal
        }
    }

    popup: T.Popup {
        objectName: control.objectName + "Popup"
        y: control.height + 4
        width: control.width
        // Every entry shows; `margins` keeps the list inside the window (Qt shrinks it, and
        // the list scrolls, only when the window is too short).
        implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
        margins: 12
        padding: 6
        transformOrigin: Item.Top

        enter: Transition {
            ParallelAnimation {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
                NumberAnimation { property: "scale"; from: 0.96; to: 1; duration: Theme.med; easing.type: Easing.OutCubic }
            }
        }
        exit: Transition {
            NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast; easing.type: Easing.OutCubic }
        }

        contentItem: ListView {
            implicitHeight: contentHeight
            clip: true
            model: control.delegateModel
            currentIndex: control.highlightedIndex
            boundsBehavior: Flickable.StopAtBounds
        }
        background: Rectangle {
            radius: 10
            color: Theme.color.raised
            border.color: Theme.color.border
        }
    }
}
