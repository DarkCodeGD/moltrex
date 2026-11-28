// SPDX-License-Identifier: GPL-3.0-or-later
// The download list's columns, shared by the header and every row so they always line up.
// Name and progress share what's left; the rest have fixed widths (the mockup's grid).
pragma Singleton
import QtQuick

QtObject {
    readonly property real gap: 12
    readonly property real padding: 14
    readonly property real size: 68
    readonly property real speed: 78
    readonly property real left: 50
    readonly property real status: 128
    readonly property real fixed: size + speed + left + status + 5 * gap + 2 * padding

    /// The name and progress columns for a list `width` wide (name gets 60 % of the rest).
    function name(width) { return Math.max(180, (width - fixed) * 0.6) }
    function progress(width) { return Math.max(120, (width - fixed) * 0.4) }
}
