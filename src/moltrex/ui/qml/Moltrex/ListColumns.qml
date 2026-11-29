// SPDX-License-Identifier: GPL-3.0-or-later
// The download list's columns, shared by the header and every row so they always line up.
// Name and progress share what's left; the rest have fixed widths (the mockup's grid).
pragma Singleton
import QtQuick

QtObject {
    readonly property real gap: 12
    readonly property real padding: 14
    readonly property real size: 68     // "2.40 GB", "1023 MB"
    readonly property real speed: 70    // "18.4 MB/s"
    readonly property real left: 58     // "1 h 5 min", "over a day" elides
    readonly property real status: 118  // icon + "Needs attention"
    readonly property real fixed: size + speed + left + status + 5 * gap + 2 * padding

    /// The name and progress columns for a list `width` wide. The name is what people scan
    /// for, so it gets two thirds of the rest; the bar reads fine short.
    function name(width) { return Math.max(180, (width - fixed) * 0.66) }
    function progress(width) { return Math.max(110, (width - fixed) * 0.34) }
}
