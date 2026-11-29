# SPDX-License-Identifier: GPL-3.0-or-later
"""Start on login, through an XDG autostart entry (golden rule 8).

The entry *is* the setting. KDE's System Settings → Autostart and GNOME Tweaks list, switch
off and remove the same file, so Moltrex reads it every time instead of keeping a copy in
settings.toml that could disagree with what the desktop will really do at the next login.

Linux only for now: Windows (a Run key in the registry) comes with Phase 3.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

#: The same name as the app's desktop file (QGuiApplication.setDesktopFileName), so the
#: desktop knows the entry starts Moltrex.
ENTRY = "moltrex.desktop"

#: Started at login, Moltrex waits in the tray instead of opening its window.
BACKGROUND_FLAG = "--background"

# The Desktop Entry spec's reserved characters: an argument holding any of them is quoted.
_RESERVED = set(" \t\"'\\><~|&;$*?#()`")
# Inside double quotes these four take a backslash.
_QUOTED_ESCAPES = set('"`$\\')


def supported() -> bool:
    """Whether this OS starts apps from an XDG autostart entry."""
    return sys.platform.startswith("linux")


def entry_path() -> Path:
    """$XDG_CONFIG_HOME/autostart/moltrex.desktop. The spec says a relative XDG_CONFIG_HOME
    is invalid and must be ignored, so that falls back to ~/.config."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return root / "autostart" / ENTRY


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
    path = entry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    exec_line = " ".join(_exec_arg(arg) for arg in [*command, BACKGROUND_FLAG])
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Moltrex\n"
        "Comment=Keeps your downloads going after you log in\n"
        f"Exec={exec_line}\n"
        "Icon=moltrex\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".moltrex-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(content)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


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


def _exec_arg(arg: str) -> str:
    """One argument as the Exec key needs it. Two layers: the Exec rules (quote an argument
    with a reserved character; inside quotes, backslash " ` $ and \\; a literal % is %%), then
    the file's string escaping, which doubles every backslash again."""
    if any(c in "\n\r" for c in arg):
        raise ValueError("an autostart command can't contain a line break")
    if arg == "" or any(c in _RESERVED for c in arg):
        arg = '"' + "".join("\\" + c if c in _QUOTED_ESCAPES else c for c in arg) + '"'
    return arg.replace("%", "%%").replace("\\", "\\\\")
