// SPDX-License-Identifier: GPL-3.0-or-later
// Moltrex's line icons (docs/DESIGN.md, "Icons"): our own paths on a 24 px grid, drawn as
// strokes so they take whatever colour the text around them has.
pragma Singleton
import QtQuick

QtObject {
    readonly property var paths: ({
        "add": "M12 5v14M5 12h14",
        "resume": "M7 5l12 7-12 7z",
        "pause": "M9 5v14M15 5v14",
        "cancel": "M6 6l12 12M18 6L6 18",
        "search": "M11 4a7 7 0 1 0 0 14a7 7 0 1 0 0-14zM20 20l-3.5-3.5",
        "settings": "M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1M15 4a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM9 10a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM17 16a2 2 0 1 0 0 4a2 2 0 1 0 0-4z",
        "sun": "M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
        "moon": "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z",
        "check": "M5 12.5l4.5 4.5L19 7.5",
        "warning": "M12 3l10 18H2zM12 10v5M12 18v.01",
        "folder": "M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h9A1.5 1.5 0 0 1 21 9.5v8A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5z",
        "download": "M12 4v11M7 10l5 5 5-5M5 20h14",
        "retry": "M4.5 12a7.5 7.5 0 1 0 2.2-5.3M4.5 4v4.5H9",
        "clock": "M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM12 8v4l3 2",
        "link": "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
        "trash": "M4 7h16M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5",
        "open": "M14 4h6v6M20 4l-9 9M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10",
        "gear": "M18.79 10.31 L21.38 10.51 L21.38 13.49 L18.79 13.69 L18.00 15.61 L19.69 17.58 L17.58 19.69 L15.61 18.00 L13.69 18.79 L13.49 21.38 L10.51 21.38 L10.31 18.79 L8.39 18.00 L6.42 19.69 L4.31 17.58 L6.00 15.61 L5.21 13.69 L2.62 13.49 L2.62 10.51 L5.21 10.31 L6.00 8.39 L4.31 6.42 L6.42 4.31 L8.39 6.00 L10.31 5.21 L10.51 2.62 L13.49 2.62 L13.69 5.21 L15.61 6.00 L17.58 4.31 L19.69 6.42 L18.00 8.39zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z",
        "back": "M19 12H5M11 6l-6 6 6 6",
        "up": "M12 19V5M6 11l6-6 6 6",
        "down": "M12 5v14M6 13l6 6 6-6",
        "first": "M5 4.5h14M12 20V9M6.5 14.5L12 9l5.5 5.5",
        "chevronDown": "M6 9l6 6 6-6",
        "chevronUp": "M6 15l6-6 6 6",
        "gauge": "M4.5 16a7.5 7.5 0 1 1 15 0M12 16l4-5"
    })
}
