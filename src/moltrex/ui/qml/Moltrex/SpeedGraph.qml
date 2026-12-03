// SPDX-License-Identifier: GPL-3.0-or-later
// The speed panel: total speed, the peak, the total limit and the last two minutes as a chart.
// "Hide graph" folds it into a one-line strip. The chart is two Shape paths rebuilt once a
// second from the controller's fixed-size history: no Canvas repaint, no growing data.
import QtQuick
import QtQuick.Shapes
import MoltrexTheme

Rectangle {
    id: panel

    property var history: []
    property string totalText: ""
    property string peakText: ""
    property string limitText: ""
    /// The user's choice ("Hide graph" / "Show graph").
    property bool collapsed: false
    /// Too little room for the chart (a short window with the details open): the strip shows
    /// whatever the user chose, and comes back to the chart when there's room again.
    property bool squeezed: false
    readonly property bool folded: collapsed || squeezed

    implicitHeight: folded ? strip.implicitHeight : full.implicitHeight
    radius: 12
    color: Theme.color.surface
    border.color: Theme.color.border
    clip: true
    Behavior on implicitHeight { NumberAnimation { duration: Theme.slow; easing.type: Easing.OutCubic } }
    Behavior on color { ColorAnimation { duration: Theme.med } }

    // --- the full panel ------------------------------------------------------------------
    Item {
        id: full
        anchors.left: parent.left
        anchors.right: parent.right
        implicitHeight: 128
        height: implicitHeight
        opacity: panel.folded ? 0 : 1
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: Theme.slow; easing.type: Easing.OutCubic } }

        Column {
            id: numbers
            x: 18
            y: 16
            width: 210
            spacing: 2
            SectionLabel { text: qsTr("Download speed") }
            Text {
                objectName: "totalSpeed"
                text: panel.totalText
                color: Theme.color.text
                font.family: Theme.fontDisplay
                font.pixelSize: 30
                font.weight: Font.DemiBold
                font.letterSpacing: -0.6
                font.features: { "tnum": 1 }
            }
            Text {
                text: qsTr("Peak %1").arg(panel.peakText)
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
                font.features: { "tnum": 1 }
            }
            Text {
                text: panel.limitText
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
        }

        Item {
            id: chart
            anchors.left: numbers.right
            anchors.leftMargin: 20
            anchors.right: parent.right
            anchors.rightMargin: 14
            anchors.top: parent.top
            anchors.topMargin: 44
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 14

            readonly property real ceiling: {
                let most = 0
                for (const v of panel.history)
                    most = Math.max(most, v)
                return Math.max(most * 1.15, 1024)  // headroom; a flat 1 KB/s floor when idle
            }
            readonly property var points: {
                const h = panel.history
                const n = h.length
                const out = []
                if (n < 2 || width <= 0)
                    return out
                for (let i = 0; i < n; i++)
                    out.push(Qt.point(i * width / (n - 1), height - 1 - h[i] / ceiling * (height - 4)))
                return out
            }

            Rectangle {  // the baseline
                anchors.bottom: parent.bottom
                width: parent.width
                height: 1
                color: Theme.color.border
            }

            Shape {
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer
                visible: chart.points.length > 1

                ShapePath {  // the warm area under the line
                    strokeWidth: -1
                    fillGradient: LinearGradient {
                        x1: 0; y1: 0; x2: 0; y2: chart.height
                        GradientStop { position: 0; color: Qt.alpha(Theme.color.accent, 0.35) }
                        GradientStop { position: 1; color: Qt.alpha(Theme.color.accent, 0.0) }
                    }
                    PathPolyline {
                        path: chart.points.concat([Qt.point(chart.width, chart.height),
                                                   Qt.point(0, chart.height)])
                    }
                }
                ShapePath {  // the line
                    strokeColor: Theme.color.accent
                    strokeWidth: 2
                    fillColor: "transparent"
                    joinStyle: ShapePath.RoundJoin
                    capStyle: ShapePath.RoundCap
                    PathPolyline { path: chart.points }
                }
            }

            // "Now": a small glowing point at the end of the line (drawn, not an effect).
            Rectangle {
                readonly property point last: chart.points.length
                    ? chart.points[chart.points.length - 1] : Qt.point(0, 0)
                visible: chart.points.length > 1
                x: last.x - width / 2
                y: last.y - height / 2
                width: 7
                height: 7
                radius: 3.5
                color: Theme.color.molten
                border.color: Qt.alpha(Theme.color.molten, 0.35)
                border.width: 3
            }
        }

        Row {
            anchors.right: parent.right
            anchors.rightMargin: 10
            anchors.top: parent.top
            anchors.topMargin: 8
            spacing: 4
            SectionLabel {
                anchors.verticalCenter: parent.verticalCenter
                text: qsTr("Last 2 min")
            }
            Button {
                objectName: "hideGraph"
                small: true
                variant: "ghost"
                text: qsTr("Hide graph")
                iconName: "chevronUp"
                onClicked: panel.collapsed = true
            }
        }
    }

    // --- the one-line strip ---------------------------------------------------------------
    Item {
        id: strip
        anchors.left: parent.left
        anchors.right: parent.right
        implicitHeight: 48
        height: implicitHeight
        opacity: panel.folded ? 1 : 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: Theme.slow; easing.type: Easing.OutCubic } }

        Row {
            x: 16
            anchors.verticalCenter: parent.verticalCenter
            spacing: 14
            SectionLabel { anchors.verticalCenter: parent.verticalCenter; text: qsTr("Download speed") }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: panel.totalText
                color: Theme.color.text
                font.family: Theme.fontDisplay
                font.pixelSize: 15
                font.weight: Font.DemiBold
                font.features: { "tnum": 1 }
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: qsTr("Peak %1").arg(panel.peakText) + " · " + panel.limitText
                color: Theme.color.text2
                font.family: Theme.fontBody
                font.pixelSize: 12
            }
        }
        Button {
            objectName: "showGraph"
            visible: !panel.squeezed  // no room to show it now: no button that does nothing
            anchors.right: parent.right
            anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            small: true
            variant: "ghost"
            text: qsTr("Show graph")
            iconName: "chevronDown"
            onClicked: panel.collapsed = false
        }
    }
}
