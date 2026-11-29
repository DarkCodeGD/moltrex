// SPDX-License-Identifier: GPL-3.0-or-later
// An on/off switch for an option that applies at once (the Settings page, D46). It shows what
// is saved, not what was clicked: the page sets `checked` from the core's answer, so the knob
// slides (with the shared ease-out) once the change has really stuck. Ember when on.
import QtQuick
import QtQuick.Templates as T
import MoltrexTheme

T.Switch {
    id: control

    implicitWidth: 42
    implicitHeight: 24
    checkable: false  // the click asks; the saved value answers (see above)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: text

    indicator: Rectangle {
        width: 42
        height: 24
        radius: 12
        color: control.checked ? Theme.color.accent : Theme.color.surface2
        border.width: 1
        border.color: control.checked ? Theme.color.accent
            : control.hovered ? Theme.color.text2 : Theme.color.border
        Behavior on color { ColorAnimation { duration: Theme.fast } }
        Behavior on border.color { ColorAnimation { duration: Theme.fast } }

        Rectangle {
            width: 18
            height: 18
            radius: 9
            y: 3
            x: control.checked ? parent.width - width - 3 : 3
            color: control.checked ? Theme.color.onAccent : Theme.color.text2
            Behavior on x { NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: Theme.fast } }
        }
        FocusRing { visible: control.visualFocus; radius: 14 }
    }
    contentItem: Item {}
}
