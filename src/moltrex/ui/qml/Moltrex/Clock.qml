// SPDX-License-Identifier: GPL-3.0-or-later
// The one clock behind everything that moves on its own (docs/DESIGN.md, "Performance rules").
// Every molten bar reads `phase` instead of running an animation of its own, so 500 downloads
// cost one animation, not 500. It only ticks while something is flowing and the window can be
// seen: a running animation keeps the GPU drawing frames, even for a window nobody looks at.
pragma Singleton
import QtQuick
import MoltrexTheme

QtObject {
    id: clock

    /// Set by the window: false while it's hidden or minimised, or nothing is downloading.
    property bool active: true
    /// 0 to 1, once per molten-flow cycle (Theme.flow ms).
    property real phase: 0
    readonly property bool ticking: flow.running

    readonly property NumberAnimation flow: NumberAnimation {
        target: clock
        property: "phase"
        from: 0
        to: 1
        duration: Math.max(1, Theme.flow)
        loops: Animation.Infinite
        running: clock.active && Theme.animate
    }
}
