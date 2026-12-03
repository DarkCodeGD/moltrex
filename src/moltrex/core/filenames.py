# SPDX-License-Identifier: GPL-3.0-or-later
"""File names that are safe on every disk Moltrex might write to (D29).

Names come from strangers: a server's Content-Disposition header, a URL, a web page's
`download` attribute. Every backend passes them through `sanitise()` before touching the disk.

The rules are the strictest common set, applied on every OS (Firefox does the same). People
copy downloads to FAT32/exFAT USB sticks and Windows shares all the time, and a name that's
fine on ext4 but illegal there would fail later, in a file manager, with no hint why.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

FALLBACK = "download"

# Bytes, not characters: ext4, btrfs and XFS cap a name at 255 BYTES of UTF-8. 240 leaves room
# for the `.<job>.part` suffix (14 bytes) while downloading, and for ` (n)` on a collision.
MAX_BYTES = 240

# Illegal on FAT/exFAT/NTFS (and "/" everywhere). Control characters are added below.
_FORBIDDEN = frozenset('<>:"/\\|?*')

# Invisible characters that can disguise a name: right-to-left overrides turn "invoice‮fdp.exe"
# into what looks like "invoiceexe.pdf", and zero-width ones hide inside look-alike names.
_INVISIBLE = frozenset(
    "​‌‍‎‏"  # zero-width space/joiners, LTR/RTL marks
    "‪‫‬‭‮"  # bidi embeddings and overrides
    "⁠⁡⁢⁣⁤"  # word joiner, invisible operators
    "⁦⁧⁨⁩"  # bidi isolates
    "﻿"  # byte-order mark
)

# Windows refuses these as a name's first part, whatever the extension ("con.txt" too).
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in "123456789¹²³"}
    | {f"LPT{i}" for i in "123456789¹²³"}
)

# Extensions that belong together: "linux.tar.gz (1)" helps nobody.
_DOUBLE_EXTENSIONS = (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tar.lz", ".tar.lzma")
_EXTENSION = re.compile(r"\.[A-Za-z0-9][A-Za-z0-9_+-]{0,15}")


def split_ext(name: str) -> tuple[str, str]:
    """`("report", ".pdf")`, `("linux-6.1", ".tar.xz")`, `("README", "")`.

    Only a short, plain suffix counts as an extension, so "Notes v2.final draft" stays whole and
    "v1.2.3-linux.zip" keeps its version number in the stem."""
    lower = name.lower()
    for double in _DOUBLE_EXTENSIONS:
        if lower.endswith(double) and len(name) > len(double):
            return name[: -len(double)], name[-len(double) :]
    dot = name.rfind(".")
    if dot > 0 and _EXTENSION.fullmatch(name, dot):
        return name[:dot], name[dot:]
    return name, ""


def numbered(name: str, n: int) -> str:
    """The `n`th alternative for a name that's taken: `report (2).pdf`, `linux (1).tar.gz`."""
    stem, ext = split_ext(name)
    return f"{stem} ({n}){ext}"


def sanitise(name: str, fallback: str = FALLBACK) -> str:
    """A safe, single-component file name, as close to `name` as the rules allow.

    Idempotent: sanitising a sanitised name changes nothing (a resumed job re-sanitises the
    name it stored, and must land on the same file)."""
    name = "".join(ch for ch in name if ch not in _INVISIBLE)
    name = re.sub(r"\s+", " ", name)  # tabs, newlines, wide Unicode spaces: one plain space
    name = "".join(map(_clean, name))
    # NFC last: removing a character can bring an accent next to a new letter, and the pair
    # must compose now, or a second pass would produce a different name.
    name = unicodedata.normalize("NFC", name)
    name = _trim(name)
    if name.split(".", 1)[0].rstrip().upper() in _RESERVED:
        name = "_" + name
    name = _trim(_fit(name))
    return name or fallback


def _clean(ch: str) -> str:
    if ch in _FORBIDDEN or ord(ch) < 32 or ord(ch) == 127:
        return "_"
    if unicodedata.category(ch) == "Cs":  # a lone surrogate: a header that wasn't UTF-8
        return "_"
    return ch


def _trim(name: str) -> str:
    """No leading dots (hidden files), no trailing dots or spaces (Windows drops them)."""
    return name.strip(" .")


def _fit(name: str) -> str:
    """Cut the stem, never the extension, until the name fits in MAX_BYTES of UTF-8."""
    if len(name.encode()) <= MAX_BYTES:
        return name
    stem, ext = split_ext(name)
    budget = MAX_BYTES - len(ext.encode())
    return stem.encode()[:budget].decode("utf-8", "ignore") + ext


def display_name(filename: str | None, url: str) -> str:
    """What to call a download: its file name, else the URL's last path segment, else the
    host. A queued job has no file name until the server is asked."""
    if filename:
        return filename
    parts = urlsplit(url)
    segment = unquote(PurePosixPath(parts.path).name)
    return segment or parts.hostname or url
