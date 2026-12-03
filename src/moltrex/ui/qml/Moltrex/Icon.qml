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

    // Always the full size×size box, never the drawing's own bounds. Shape sets its implicit
    // size to the path's bottom-right corner, so a "+" spanning 5..19 on the 24 px grid made a
    // 13 px box instead of 16, and centring that box drew every icon ~1 px low and right of
    // the text beside it. With the whole grid as the box, centring the box centres the icon.
    width: size
    height: size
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
