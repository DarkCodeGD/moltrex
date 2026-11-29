# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop Entry files (freedesktop.org): where they live, how Exec is written, and the
app-menu launcher for a Moltrex run from source.

The autostart entry (autostart.py) and the launcher share these rules, so a path with spaces
or quotes (a project folder like "Vibe Coded Apps") is quoted the same way in both.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

#: The launcher's file name: the same as QGuiApplication.setDesktopFileName, so the desktop
#: ties the running window to it (icon and name in the taskbar, grouping on Wayland).
LAUNCHER = "moltrex.desktop"

#: Marks a launcher this module wrote, so remove_launcher() never deletes someone else's file
#: (a packaged Moltrex's, or one the user edited by hand into something else).
MARKER = "X-Moltrex-Source-Launcher=true"

# The Desktop Entry spec's reserved characters: an argument holding any of them is quoted.
_RESERVED = set(" \t\"'\\><~|&;$*?#()`")
# Inside double quotes these four take a backslash.
_QUOTED_ESCAPES = set('"`$\\')


def xdg_home(variable: str, fallback: str) -> Path:
    """$XDG_CONFIG_HOME, $XDG_DATA_HOME and friends. The spec says a relative value is invalid
    and must be ignored, so that (and an empty one) falls back to ~/<fallback>."""
    value = os.environ.get(variable, "")
    return Path(value) if value and Path(value).is_absolute() else Path.home() / fallback


def exec_arg(arg: str) -> str:
    r"""One argument as the Exec key needs it. Two layers: the Exec rules (quote an argument
    with a reserved character; inside quotes, backslash " ` $ and \; a literal % is %%), then
    the file's string escaping, which doubles every backslash again."""
    if any(c in "\n\r" for c in arg):
        raise ValueError("a desktop entry's command can't contain a line break")
    if arg == "" or any(c in _RESERVED for c in arg):
        arg = '"' + "".join("\\" + c if c in _QUOTED_ESCAPES else c for c in arg) + '"'
    return arg.replace("%", "%%").replace("\\", "\\\\")


def exec_line(command: Sequence[str]) -> str:
    """A whole command for the Exec key (field codes like %U are added after, unquoted)."""
    return " ".join(exec_arg(arg) for arg in command)


def write_atomically(path: Path, content: str) -> None:
    """Write to a temp file beside `path` and rename it over, so a crash never leaves half a
    file for the desktop to read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".moltrex-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(content)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def launcher_path() -> Path:
    return xdg_home("XDG_DATA_HOME", ".local/share") / "applications" / LAUNCHER


def icons_home() -> Path:
    return xdg_home("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor"


def install_launcher(command: Sequence[str], icons: Path) -> list[Path]:
    """Put Moltrex in the app menu for this user: the launcher, which runs `command` with any
    links it's given, plus every icon file under `icons` (a hicolor tree) in the user's icon
    theme. Returns the files written. Installing again replaces them."""
    written: list[Path] = []
    for source in sorted(p for p in icons.rglob("*") if p.is_file()):
        target = icons_home() / source.relative_to(icons)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        written.append(target)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Moltrex (dev)\n"
        "GenericName=Download Manager\n"
        "Comment=Download files faster, pause and resume them, and keep them tidy\n"
        f"Exec={exec_line(command)} %U\n"
        "Icon=moltrex\n"
        "Terminal=false\n"
        "Categories=Network;FileTransfer;Qt;\n"
        "Keywords=download;downloader;manager;\n"
        "StartupNotify=true\n"
        "StartupWMClass=moltrex\n"
        f"{MARKER}\n"
    )
    write_atomically(launcher_path(), content)
    written.append(launcher_path())
    return written


def remove_launcher(icons: Path) -> list[Path]:
    """Undo install_launcher: the launcher (only if this module wrote it) and the icon files
    named like the ones under `icons`. Returns the files removed; already gone is fine."""
    removed: list[Path] = []
    path = launcher_path()
    try:
        ours = MARKER in path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        ours = False
    if ours:
        path.unlink()
        removed.append(path)
    for source in sorted(p for p in icons.rglob("*") if p.is_file()):
        target = icons_home() / source.relative_to(icons)
        if target.is_file():
            target.unlink()
            removed.append(target)
    return removed
