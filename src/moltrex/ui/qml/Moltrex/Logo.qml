// SPDX-License-Identifier: GPL-3.0-or-later
// The molten droplet and the name (a placeholder until the app-icon item).
import QtQuick
import QtQuick.Shapes
import MoltrexTheme

Row {
    spacing: 10

    Shape {
        width: 24
        height: 24
        anchors.verticalCenter: parent.verticalCenter
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeWidth: -1
            fillGradient: LinearGradient {
                x1: 0; y1: 2; x2: 0; y2: 22
                GradientStop { position: 0; color: "#FFB347" }
                GradientStop { position: 0.55; color: "#F26B1D" }
                GradientStop { position: 1; color: "#B8400E" }
            }
            PathSvg { path: "M12 2.5c3.6 4.6 7 8.6 7 12.2A7 7 0 0 1 5 14.7c0-3.6 3.4-7.6 7-12.2z" }
        }
        ShapePath {
            strokeColor: Qt.rgba(0.1, 0.05, 0.02, 0.4)
            strokeWidth: 1.6
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathSvg { path: "M8.6 14.6a3.4 3.4 0 0 0 3.4 3.4" }
        }
    }
    Text {
        anchors.verticalCenter: parent.verticalCenter
        text: "Moltrex"
        color: Theme.color.text
        font.family: Theme.fontDisplay
        font.pixelSize: 19
        font.weight: Font.DemiBold
        font.letterSpacing: -0.2
    }
}
