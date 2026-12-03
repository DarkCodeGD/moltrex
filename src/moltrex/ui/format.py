# SPDX-License-Identifier: GPL-3.0-or-later
"""How numbers and names read in the UI: "2.40 GB", "18.4 MB/s", "about 50 s" (docs/DESIGN.md,
"Words"). Pure functions, tested like the core. The words and units are translated (D54);
the numbers keep a dot for now, until a first translation brings the user's number format.

Sizes use 1024-based units with the everyday labels (KB, MB, GB), like browsers do, and three
significant figures: "2.40 GB", "11.6 MB", "412 MB". Enough to see movement, never noise.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from moltrex.core.filenames import display_name as display_name  # the views call fmt.display_name
from moltrex.ui.words import translate

_UNIT_COUNT = 5  # B, KB, MB, GB, TB
_BADGE_ALIASES = {"APPIMAGE": "APP", "JPEG": "JPG", "TIFF": "TIF", "HTML": "HTM"}


def size(n: int | float | None) -> str:
    """Bytes as people read them. None (the server didn't say) is an empty string."""
    if n is None:
        return ""
    value = float(max(n, 0))
    unit = 0
    while value >= 1024 and unit < _UNIT_COUNT - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return _in_unit(str(int(value)), 0)
    if value >= 1000 and unit < _UNIT_COUNT - 1:  # "0.98 GB" reads better than "1010 MB"
        value /= 1024
        unit += 1
    digits = 2 if value < 10 else 1 if value < 100 else 0
    return _in_unit(f"{value:.{digits}f}", unit)


def _in_unit(number: str, unit: int) -> str:
    """`number` with its unit, worded for the user's language ("412 MB", "412 Mo")."""
    match unit:
        case 0:
            words = translate("Format", "{number} B")
        case 1:
            words = translate("Format", "{number} KB")
        case 2:
            words = translate("Format", "{number} MB")
        case 3:
            words = translate("Format", "{number} GB")
        case _:
            words = translate("Format", "{number} TB")
    return words.format(number=number)


def speed(bytes_per_second: float) -> str:
    """Like "18.4 MB/s"; nothing at all when stalled, so a column doesn't fill with "0 B/s"."""
    if bytes_per_second < 1:
        return ""
    return per_second(size(bytes_per_second))


def per_second(amount: str) -> str:
    """ "18.4 MB" a second: "18.4 MB/s"."""
    return translate("Format", "{amount}/s").format(amount=amount)


def no_speed() -> str:
    """What a total reads when nothing moves: "0 B/s"."""
    return per_second(size(0))


def done_of(size_done: int, size_total: int | None) -> str:
    """Like "1.49 GB of 2.40 GB", or just "1.49 GB" when the total is unknown."""
    if size_total is None:
        return size(size_done)
    return translate("Format", "{done} of {total}").format(
        done=size(size_done), total=size(size_total)
    )


def eta(seconds: float | None) -> str:
    """Time left, short and calm: "50 s", "4 min", "1 h 5 min", "over a day"."""
    if seconds is None or seconds < 0:
        return ""
    s = round(seconds)
    if s < 60:
        return translate("Format", "{seconds} s").format(seconds=max(s, 1))
    minutes = round(s / 60)
    if minutes < 60:
        return translate("Format", "{minutes} min").format(minutes=minutes)
    hours, minutes = divmod(minutes, 60)
    if hours >= 24:
        return translate("Format", "over a day")
    if minutes:
        return translate("Format", "{hours} h {minutes} min").format(hours=hours, minutes=minutes)
    return translate("Format", "{hours} h").format(hours=hours)


def percent(fraction: float | None) -> str:
    """Like "62%", rounded down: a download at 99.7% must not say 100% before it's done."""
    if fraction is None:
        return ""
    whole = int(min(max(fraction, 0.0), 1.0) * 100)
    return translate("Format", "{percent}%").format(percent=whole)


def kind(category: str) -> str:
    """What one file is, from its category key: "Disk image", "Video", "File"."""
    names = {
        "videos": translate("Format", "Video"),
        "music": translate("Format", "Audio"),
        "pictures": translate("Format", "Picture"),
        "documents": translate("Format", "Document"),
        "archives": translate("Format", "Archive"),
        "programs": translate("Format", "Program"),
        "disk_images": translate("Format", "Disk image"),
        "models": translate("Format", "AI model"),
    }
    return names.get(category, translate("Format", "File"))


def host(url: str) -> str:
    """The host, like "download.kde.org": where a download comes from, as people say it."""
    return urlsplit(url).hostname or ""


def type_badge(name: str) -> str:
    """The little type tag on a row: "ISO", "PDF", "APP"; "FILE" when there's no extension."""
    suffix = PurePosixPath(name).suffix.lstrip(".").upper()
    if not suffix or not suffix.isalnum():
        return translate("Format", "FILE")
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
    return translate("Format", "none") if kib_per_s <= 0 else speed(kib_per_s * 1024)
