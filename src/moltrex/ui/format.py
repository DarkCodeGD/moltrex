# SPDX-License-Identifier: GPL-3.0-or-later
"""How numbers and names read in the UI: "2.40 GB", "18.4 MB/s", "about 50 s" (docs/DESIGN.md,
"Words"). Pure functions, no Qt, so they're tested like the core.

Sizes use 1024-based units with the everyday labels (KB, MB, GB), like browsers do, and three
significant figures: "2.40 GB", "11.6 MB", "412 MB". Enough to see movement, never noise.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

_UNITS = ("B", "KB", "MB", "GB", "TB")
_BADGE_ALIASES = {"APPIMAGE": "APP", "JPEG": "JPG", "TIFF": "TIF", "HTML": "HTM"}


def size(n: int | float | None) -> str:
    """Bytes as people read them. None (the server didn't say) is an empty string."""
    if n is None:
        return ""
    value = float(max(n, 0))
    unit = 0
    while value >= 1024 and unit < len(_UNITS) - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return f"{int(value)} B"
    if value >= 1000 and unit < len(_UNITS) - 1:  # "0.98 GB" reads better than "1010 MB"
        value /= 1024
        unit += 1
    digits = 2 if value < 10 else 1 if value < 100 else 0
    return f"{value:.{digits}f} {_UNITS[unit]}"


def speed(bytes_per_second: float) -> str:
    """Like "18.4 MB/s"; nothing at all when stalled, so a column doesn't fill with "0 B/s"."""
    if bytes_per_second < 1:
        return ""
    return size(bytes_per_second) + "/s"


def done_of(size_done: int, size_total: int | None) -> str:
    """Like "1.49 GB of 2.40 GB", or just "1.49 GB" when the total is unknown."""
    if size_total is None:
        return size(size_done)
    return f"{size(size_done)} of {size(size_total)}"


def eta(seconds: float | None) -> str:
    """Time left, short and calm: "50 s", "4 min", "1 h 5 min", "over a day"."""
    if seconds is None or seconds < 0:
        return ""
    s = round(seconds)
    if s < 60:
        return f"{max(s, 1)} s"
    minutes = round(s / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours >= 24:
        return "over a day"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def percent(fraction: float | None) -> str:
    """Like "62%", rounded down: a download at 99.7% must not say 100% before it's done."""
    if fraction is None:
        return ""
    return f"{int(min(max(fraction, 0.0), 1.0) * 100)}%"


def display_name(filename: str | None, url: str) -> str:
    """What to call a download: its file name, else the URL's last path segment, else the
    host. A queued job has no file name until the server is asked."""
    if filename:
        return filename
    parts = urlsplit(url)
    segment = unquote(PurePosixPath(parts.path).name)
    return segment or parts.hostname or url


def host(url: str) -> str:
    """The host, like "download.kde.org": where a download comes from, as people say it."""
    return urlsplit(url).hostname or ""


def type_badge(name: str) -> str:
    """The little type tag on a row: "ISO", "PDF", "APP"; "FILE" when there's no extension."""
    suffix = PurePosixPath(name).suffix.lstrip(".").upper()
    if not suffix or not suffix.isalnum():
        return "FILE"
    suffix = _BADGE_ALIASES.get(suffix, suffix)
    return suffix[:4]


def folder(path: str | Path, home: Path | None = None) -> str:
    """A folder as people say it: "~/Downloads" rather than "/home/sam/Downloads"."""
    p = Path(path)
    home = Path.home() if home is None else home
    try:
        rest = p.relative_to(home)
    except ValueError:
        return str(p)
    return "~" if rest == Path() else f"~/{rest.as_posix()}"


def speed_limit(kib_per_s: int) -> str:
    """A limit in KiB/s as people read it: "none", "512 KB/s", "2.00 MB/s"."""
    return "none" if kib_per_s <= 0 else speed(kib_per_s * 1024)
