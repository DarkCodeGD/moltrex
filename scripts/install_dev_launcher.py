# SPDX-License-Identifier: GPL-3.0-or-later
"""Put Moltrex, run from this folder, in your app menu (or take it out again).

    uv run python scripts/install_dev_launcher.py           # add "Moltrex (dev)"
    uv run python scripts/install_dev_launcher.py --remove  # take it out

It writes ~/.local/share/applications/moltrex.desktop, which starts this checkout's Python
(the project's .venv), and copies the icons into ~/.local/share/icons/hicolor. Only your user
account is touched, nothing system-wide. A packaged Moltrex (Phase 3) replaces this.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from moltrex.platform import autostart, desktop_entry

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "data" / "icons" / "hicolor"


def refresh_menus() -> None:
    """Ask the desktop to look at the menu again now rather than at the next login. Best
    effort: each tool is optional and a failure only delays the menu entry."""
    for tool in (
        ["kbuildsycoca6"],
        ["update-desktop-database", str(desktop_entry.launcher_path().parent)],
    ):
        if shutil.which(tool[0]):
            # A fixed tool name and our own folder, never input from anywhere else.
            subprocess.run(tool, check=False, capture_output=True, timeout=60)  # noqa: S603
    icons = desktop_entry.icons_home()
    if icons.is_dir():
        icons.touch()  # icon caches notice a newer folder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add Moltrex (dev) to your app menu.")
    parser.add_argument("--remove", action="store_true", help="take it out again")
    args = parser.parse_args(argv)
    if args.remove:
        changed = desktop_entry.remove_launcher(ICONS)
        verb = "Removed"
    else:
        changed = desktop_entry.install_launcher(autostart.launch_command(), ICONS)
        verb = "Wrote"
    refresh_menus()
    for path in changed:
        sys.stdout.write(f"{verb} {path}\n")
    if not args.remove:
        sys.stdout.write("Moltrex (dev) is in your app menu now.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
