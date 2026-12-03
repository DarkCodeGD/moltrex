# SPDX-License-Identifier: GPL-3.0-or-later
"""Where Moltrex keeps its files, per OS conventions (golden rule 8).

On Linux these follow the XDG Base Directory spec through platformdirs:

    config  ~/.config/moltrex            settings.toml (D19)
    data    ~/.local/share/moltrex       queue.db (D3)
    logs    ~/.local/state/moltrex/log   rotating log files
    downloads  ~/Downloads (XDG_DOWNLOAD_DIR)  where files go unless the settings say otherwise

On Windows platformdirs maps the same calls to %APPDATA% / %LOCALAPPDATA%, so callers never
branch on the OS. Each call reads the environment fresh (so tests can redirect XDG_* to a
temp dir), and nothing is created here: the caller that writes a file creates its folder.
"""

from __future__ import annotations

from pathlib import Path

from platformdirs import PlatformDirs

APP_NAME = "moltrex"


def _dirs() -> PlatformDirs:
    return PlatformDirs(APP_NAME, appauthor=False)


def config_dir() -> Path:
    """User settings (settings.toml)."""
    return Path(_dirs().user_config_dir)


def log_dir() -> Path:
    """Rotating log files (XDG state dir on Linux)."""
    return Path(_dirs().user_log_dir)


def state_dir() -> Path:
    """What the app remembers between runs that isn't a setting or a download, such as the
    window's size (XDG state dir on Linux: ~/.local/state/moltrex)."""
    return Path(_dirs().user_state_dir)


def data_dir() -> Path:
    """App data that must survive restarts (the download queue)."""
    return Path(_dirs().user_data_dir)


def runtime_dir() -> Path:
    """Per-session files that must not outlive the login: the app's local socket and its
    single-instance lock (D35). $XDG_RUNTIME_DIR/moltrex on Linux (/run/user/<uid>, private
    to the user and cleared at logout)."""
    return Path(_dirs().user_runtime_dir)


def downloads_dir() -> Path:
    """The user's Downloads folder (XDG user-dirs on Linux, so a localised name like
    ~/Téléchargements is respected)."""
    return Path(_dirs().user_downloads_dir)
