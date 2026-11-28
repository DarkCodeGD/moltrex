// SPDX-License-Identifier: GPL-3.0-or-later
// The molten progress bar (docs/DESIGN.md, "Download states").
//
//   active   lava flowing slowly left, with a small glowing head      (size unknown: a sliding
//   paused   cooled rock, still                                         segment of lava instead)
//   queued   the empty track (or cooled rock up to what's already there)
//   done     gold, with one soft pulse at the moment it finishes
//   failed   crimson, stopped where it failed
//
// How the lava flows inside rounded ends without clipping or effect layers (both banned on list
// rows): the fill is one Shape, a rounded rectangle painted with a repeating gradient
// (RepeatSpread). Sliding the gradient's start point with the shared Clock moves the pattern
// inside the shape; the shape itself never moves. One item, one draw call, no per-bar timer.
import QtQuick
import QtQuick.Shapes
import MoltrexTheme

Item {
    id: bar

    /// 0 to 1; anything below 0 means the size is unknown.
    property real value: 0
    /// active | queued | paused | done | failed (the model's stateKey)
    property string kind: "queued"

    readonly property bool indeterminate: value < 0
    readonly property bool flowing: kind === "active"
    /// The fill's width, gliding to each new value: the core reports ~5 times a second, the
    /// eye should see a flow, not steps.
    property real shown: Math.max(0, Math.min(1, value))
    readonly property real fillWidth: width * shown
    /// One wave of lava: twice the bar, so it reads as a slow broad flow, not stripes.
    readonly property real period: Math.max(120, width * 2)

    implicitWidth: 200
    implicitHeight: 6

    // With motion off every duration is 0, and a 0 ms animation lands at once: no special case.
    Behavior on shown {
        NumberAnimation { duration: Theme.med; easing.type: Easing.OutCubic }
    }

    // The empty track.
    Rectangle {
        anchors.fill: parent
        radius: height / 2
        color: Theme.color.track
    }

    // Everything but lava is one solid, rounded colour.
    Rectangle {
        id: solid
        objectName: "solidFill"
        visible: !bar.flowing && width > 0
        width: bar.fillWidth
        height: parent.height
        radius: height / 2
        color: bar.kind === "done" ? Theme.color.goldFill
             : bar.kind === "failed" ? Theme.color.crimson
             : Theme.color.cooled
        Behavior on color { ColorAnimation { duration: Theme.med } }
    }

    // The lava: a rounded rectangle (or, size unknown, a sliding segment) with a moving
    // repeating gradient.
    Shape {
        id: lava
        objectName: "lava"
        visible: bar.flowing && segmentWidth > 0
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer

        // Size unknown: a third of the track slides across, clamped to the track's ends.
        readonly property real segment: bar.width / 3
        readonly property real travel: bar.width + segment
        readonly property real segmentStart: bar.indeterminate
            ? Math.max(0, Clock.phase * travel - segment) : 0
        readonly property real segmentEnd: bar.indeterminate
            ? Math.min(bar.width, Clock.phase * travel) : bar.fillWidth
        readonly property real segmentWidth: Math.max(0, segmentEnd - segmentStart)

        ShapePath {
            strokeWidth: -1
            fillGradient: LinearGradient {
                x1: -Clock.phase * bar.period
                x2: x1 + bar.period
                y1: 0
                y2: 0
                spread: ShapeGradient.RepeatSpread
                GradientStop { position: 0.0; color: Theme.color.emberDeep }
                GradientStop { position: 0.2; color: Theme.color.accent }
                GradientStop { position: 0.3; color: Theme.color.molten }
                GradientStop { position: 0.4; color: Theme.color.accent }
                GradientStop { position: 0.6; color: Theme.color.emberDeep }
                GradientStop { position: 0.7; color: Theme.color.accent }
                GradientStop { position: 0.8; color: Theme.color.molten }
                GradientStop { position: 0.9; color: Theme.color.accent }
                GradientStop { position: 1.0; color: Theme.color.emberDeep }
            }
            PathRectangle {
                x: lava.segmentStart
                y: 0
                width: lava.segmentWidth
                height: bar.height
                radius: bar.height / 2
            }
        }
    }

    // The glowing head: drawn, not an effect. A soft fade into molten and a bright edge.
    Item {
        objectName: "head"
        visible: bar.flowing && bar.fillWidth > bar.height  // size unknown: fillWidth is 0
        x: bar.fillWidth - width
        width: Math.min(14, bar.fillWidth)
        height: bar.height

        Rectangle {
            anchors.fill: parent
            radius: height / 2
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: "transparent" }
                GradientStop { position: 1.0; color: Theme.color.molten }
            }
            opacity: 0.55
        }
        Rectangle {
            anchors.right: parent.right
            width: 2
            height: parent.height
            radius: 1
            color: Theme.color.molten
        }
    }

    // One soft gold pulse when a download finishes while you watch (not for ones loaded done).
    Rectangle {
        id: pulse
        objectName: "pulse"
        anchors.fill: solid
        radius: height / 2
        color: Theme.color.gold
        opacity: 0
    }

    SequentialAnimation {
        id: pulseAnimation
        NumberAnimation { target: pulse; property: "opacity"; to: 0.7; duration: Theme.fast; easing.type: Easing.OutCubic }
        NumberAnimation { target: pulse; property: "opacity"; to: 0; duration: Theme.slow * 2; easing.type: Easing.OutCubic }
    }

    property string _lastKind: ""
    signal finished()

    onKindChanged: {
        // QML doesn't call this for the starting value, so a download that was already done
        // when its row appeared never pulses.
        if (kind === "done" && _lastKind !== "done") {
            bar.finished()
            pulseAnimation.restart()
        }
        _lastKind = kind
    }
    Component.onCompleted: _lastKind = kind
}
