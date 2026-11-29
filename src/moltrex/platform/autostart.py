# SPDX-License-Identifier: GPL-3.0-or-later
"""Start on login, through an XDG autostart entry (golden rule 8).

The entry *is* the setting. KDE's System Settings → Autostart and GNOME Tweaks list, switch
off and remove the same file, so Moltrex reads it every time instead of keeping a copy in
settings.toml that could disagree with what the desktop will really do at the next login.

Linux only for now: Windows (a Run key in the registry) comes with Phase 3.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from moltrex.platform.desktop_entry import exec_line, write_atomically, xdg_home

#: The same name as the app's desktop file (QGuiApplication.setDesktopFileName), so the
#: desktop knows the entry starts Moltrex.
ENTRY = "moltrex.desktop"

#: Started at login, Moltrex waits in the tray instead of opening its window.
BACKGROUND_FLAG = "--background"


def supported() -> bool:
    """Whether this OS starts apps from an XDG autostart entry."""
    return sys.platform.startswith("linux")


def entry_path() -> Path:
    """$XDG_CONFIG_HOME/autostart/moltrex.desktop (a relative XDG_CONFIG_HOME is ignored, as
    the spec says, so that falls back to ~/.config)."""
    return xdg_home("XDG_CONFIG_HOME", ".config") / "autostart" / ENTRY


def launch_command() -> list[str]:
    """How to start this same Moltrex again: the interpreter running it now, so a virtual
    environment and a distro package both work without relying on PATH at login."""
    return [sys.executable, "-m", "moltrex"]


def is_enabled() -> bool:
    """True when the desktop will start Moltrex at login: the entry exists and isn't switched
    off (KDE writes Hidden=true; GNOME's tools write X-GNOME-Autostart-enabled=false)."""
    try:
        text = entry_path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False  # missing (the usual case) or unreadable: the desktop won't run it either
    keys = _desktop_entry_keys(text)
    return (
        keys.get("Hidden", "false").lower() != "true"
        and keys.get("X-GNOME-Autostart-enabled", "true").lower() != "false"
    )


def enable(command: Sequence[str]) -> None:
    """Write the entry so the desktop runs `command` (plus --background) at login. Written to a
    temp file and renamed over the old one, so a crash never leaves half an entry."""
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Moltrex\n"
        "Comment=Keeps your downloads going after you log in\n"
        f"Exec={exec_line([*command, BACKGROUND_FLAG])}\n"
        "Icon=moltrex\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    write_atomically(entry_path(), content)


def disable() -> None:
    """Remove the entry (already gone is fine)."""
    entry_path().unlink(missing_ok=True)


def _desktop_entry_keys(text: str) -> dict[str, str]:
    """The keys of the [Desktop Entry] group (other groups, like actions, don't count)."""
    keys: dict[str, str] = {}
    group = ""
    for raw in text.splitlines():
        line = raw.strip()  # comments and blank lines match neither branch
        if line.startswith("["):  # a group header (no key starts with "[")
            group = line[1:-1]
        elif group == "Desktop Entry" and "=" in line:
            key, value = line.split("=", 1)
            keys[key.strip()] = value.strip()
    return keys
