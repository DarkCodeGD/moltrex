// SPDX-License-Identifier: GPL-3.0-or-later
// One line icon from Icons.qml, in the colour of the text it sits with.
import QtQuick
import QtQuick.Shapes
import MoltrexTheme

Shape {
    id: icon

    property string name: ""
    property color color: Theme.color.text
    property real size: 16

    implicitWidth: size
    implicitHeight: size
    preferredRendererType: Shape.CurveRenderer
    visible: name !== ""

    ShapePath {
        scale: Qt.size(icon.size / 24, icon.size / 24)
        strokeColor: icon.color
        strokeWidth: Math.max(1.25, 1.8 * icon.size / 24)
        fillColor: "transparent"
        capStyle: ShapePath.RoundCap
        joinStyle: ShapePath.RoundJoin
        PathSvg { path: Icons.paths[icon.name] || "" }
    }
}
