# SPDX-License-Identifier: GPL-3.0-or-later
"""What a downloaded file is called, and how it gets that name without overwriting anything.

The name, in order of trust (D29):

1. The user's or the browser's choice (the task's `filename`).
2. The server's Content-Disposition header: `filename*` (RFC 5987, any charset) beats
   `filename`, as RFC 6266 says. Real servers break the rules in a few common ways (raw UTF-8,
   %-encoding in a plain `filename`, RFC 2047 encoded words, missing quotes), and those are
   read the way browsers read them.
3. The last segment of the final URL (after redirects).
4. "download".

If the result has no extension, the Content-Type adds one ("download" + application/pdf =
"download.pdf"). Every candidate goes through `core.filenames.sanitise`.
"""

from __future__ import annotations

import codecs
import email.header
import itertools
import logging
import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import unquote

from yarl import URL

from moltrex.core.filenames import FALLBACK, numbered, sanitise, split_ext
from moltrex.core.organise import OrganiseRules

log = logging.getLogger(__name__)

# The standard library's own table only: `mimetypes.MimeTypes()` doesn't read /etc/mime.types
# or the Windows registry, so a name doesn't depend on what the machine has installed.
_MIME = mimetypes.MimeTypes()
_NO_EXTENSION_FOR = frozenset(
    {
        "application/octet-stream",  # "some bytes": .bin would be a guess, not a fact
        "binary/octet-stream",
        "application/download",
        "application/x-download",
        "application/force-download",
        "application/unknown",
    }
)
_PERCENT_ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
_PARAM = re.compile(r"\s*([^\s=;]+)\s*=\s*")
MAX_COLLISIONS = 10_000


def resolve(
    chosen: str | None, content_disposition: str | None, url: URL, content_type: str | None
) -> str:
    """The file name for a download, from the best source available (see the module doc)."""
    if chosen:
        return sanitise(chosen)
    raw = disposition_filename(content_disposition) if content_disposition else None
    if not raw:
        # raw_path: yarl's .path is decoded already, and "a%2Fb.txt" must not split at the /
        raw = unquote(url.raw_path.rsplit("/", 1)[-1], errors="replace")
    name = sanitise(raw)
    if not split_ext(name)[1] and (ext := _extension_for(content_type)):
        name = sanitise(name + ext)
    return name


def disposition_filename(header: str) -> str | None:
    """The file name a Content-Disposition header asks for, or None.

    `attachment; filename="r.pdf"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf` -> "résumé.pdf"."""
    params = _params(header)
    if (extended := params.get("filename*")) and (decoded := _decode_extended(extended)):
        return decoded
    plain = params.get("filename")
    if not plain:
        return None
    if plain.startswith("=?") and plain.endswith("?="):  # RFC 2047, as some mail-ish servers send
        try:
            parts = email.header.decode_header(plain)
            return "".join(
                p.decode(c or "ascii", "replace") if isinstance(p, bytes) else p for p, c in parts
            )
        except (LookupError, ValueError):
            return plain
    if _PERCENT_ESCAPE.search(plain):  # "na%C3%AFve.txt": browsers decode it when it's UTF-8
        try:
            return unquote(plain, errors="strict")
        except UnicodeDecodeError:
            return plain
    return plain


def _params(header: str) -> dict[str, str]:
    """`attachment; a=1; b="x;y"` -> {"a": "1", "b": "x;y"}. First occurrence wins; garbage
    between parameters is skipped rather than failing the whole header."""
    params: dict[str, str] = {}
    semi = header.find(";")
    pos = len(header) if semi < 0 else semi + 1
    while pos < len(header):
        match = _PARAM.match(header, pos)
        if match is None:  # not `key=`: skip to the next parameter
            nxt = header.find(";", pos)
            pos = len(header) if nxt < 0 else nxt + 1
            continue
        key, pos = match.group(1).lower(), match.end()
        if pos < len(header) and header[pos] == '"':
            value, pos = _quoted(header, pos + 1)
        else:  # a token, or (against the RFC, but common) an unquoted name with spaces
            nxt = header.find(";", pos)
            end = len(header) if nxt < 0 else nxt
            value, pos = header[pos:end].strip(), end
        params.setdefault(key, value)
        nxt = header.find(";", pos)
        pos = len(header) if nxt < 0 else nxt + 1
    return params


def _quoted(header: str, pos: int) -> tuple[str, int]:
    """A quoted-string's content from just after its opening quote; returns (value, end)."""
    out: list[str] = []
    while pos < len(header) and header[pos] != '"':
        if header[pos] == "\\" and pos + 1 < len(header):
            pos += 1
        out.append(header[pos])
        pos += 1
    return "".join(out), pos + 1


def _decode_extended(value: str) -> str | None:
    """RFC 5987 `charset'language'%-encoded`. None if it can't be read."""
    charset, quote1, rest = value.strip().strip('"').partition("'")
    _language, quote2, encoded = rest.partition("'")
    if not (quote1 and quote2 and charset):
        return None
    try:
        codecs.lookup(charset)  # unquote() only decodes when there's a %, so check it up front
        return unquote(encoded, encoding=charset, errors="strict")
    except (LookupError, UnicodeDecodeError):
        return None


def _extension_for(content_type: str | None) -> str | None:
    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in _NO_EXTENSION_FOR:
        return None
    return _MIME.guess_extension(mime)


# --- the final move ----------------------------------------------------------------------------


def place(part: Path, name: str, rules: OrganiseRules | None = None) -> Path:
    """Move the finished `part` to `name`, or `name (1)`, `name (2)` ... whichever is free. An
    existing file is never replaced, even if another download (or another program) takes the
    name at the same moment. Blocking: run it on the disk pool.

    With `rules`, the file goes into its per-type subfolder ("Videos", ...; D30). Sorting is a
    nicety: if that folder can't be made or written to, or it's on another drive (a symlink to
    a second disk), the file stays in the download folder rather than failing at 100%."""
    base = part.parent
    if rules is not None:
        folder = base / rules.folder_for(name)
        try:
            folder.mkdir(exist_ok=True)
            return _place_in(part, name, folder)
        except OSError as exc:
            log.warning(
                "couldn't sort %s into %s (%s); leaving it in %s", name, folder.name, exc, base
            )
    return _place_in(part, name, base)


def _place_in(part: Path, name: str, folder: Path) -> Path:
    for n in itertools.count():
        if n > MAX_COLLISIONS:
            raise FileExistsError(f"no free name for {name} in {folder}")
        target = folder / (name if n == 0 else numbered(name, n))
        if _move_unless_taken(part, target):
            return target
    raise AssertionError("unreachable")  # pragma: no cover


def _move_unless_taken(part: Path, target: Path) -> bool:
    """Rename `part` to `target` unless `target` exists. Returns False if it does.

    A hard link fails atomically when the name is taken, which a plain rename on Linux doesn't
    (it silently replaces). Filesystems without hard links (FAT32/exFAT sticks, some network
    shares) fall back to check-then-rename: a tiny window, logged, and the best they allow.
    On Windows a rename never replaces anyway."""
    try:
        os.link(part, target)
    except FileExistsError:
        return False
    except OSError as exc:
        if os.name != "nt":
            if os.path.lexists(target):
                return False
            log.debug("no hard links in %s (%s): plain rename", target.parent, exc)
        try:
            Path(part).rename(target)
        except FileExistsError:  # Windows: the name was taken
            return False
        return True
    try:
        part.unlink()  # the file now lives under its final name; drop the .part name
    except OSError:
        target.unlink(missing_ok=True)  # all or nothing: never one file under two names
        raise
    return True


__all__ = ["FALLBACK", "disposition_filename", "place", "resolve"]
