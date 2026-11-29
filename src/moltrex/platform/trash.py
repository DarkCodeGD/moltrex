# SPDX-License-Identifier: GPL-3.0-or-later
"""The system's Trash (golden rule 8): where "move the files to the Trash too" sends them.

Qt implements the freedesktop.org Trash spec on Linux (the home Trash, or the `.Trash-<uid>`
folder on another drive, with the `.trashinfo` file Dolphin and Files need to put it back) and
the Recycle Bin on Windows, so a file Moltrex throws away can always be restored by the user.
Only QtCore is needed, and it's imported here, not at startup: a forwarding launch never loads
Qt.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFile


def move_to_trash(path: Path) -> None:
    """Move `path` to the Trash; OSError if the system won't (no Trash on that drive, no
    permission)."""
    if not QFile.moveToTrash(str(path)):
        raise OSError(f"the Trash didn't take {path.name}")
