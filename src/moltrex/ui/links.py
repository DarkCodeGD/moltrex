# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding the links in whatever the user pasted or dropped: pure functions, no Qt.

People paste one link per line, a messy chat message, or a list copied from a web page; a
browser drags a link along with its text. `scan_links` keeps every link, in order and once,
and counts the lines that had none, so the Add dialog can say "2 links ready · 1 line without
a link is skipped" before anything is queued.

What counts as a link: `scheme://host...` for any scheme but `file` (which backend can fetch
it is the core's call, and it says so in plain words), and `magnet:` links, which have no host.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

#: Wrapping that comes along with a pasted link: <https://x>, "https://x", (https://x).
_LEADING = "<([{\"'"
#: Punctuation that ends a sentence rather than a link: "Get it at https://x/a.iso."
_TRAILING = ".,;:!?\"'>"
_CLOSERS = {")": "(", "]": "[", "}": "{"}


@dataclass(frozen=True, slots=True)
class LinkScan:
    links: tuple[str, ...]  # in the order they appeared, each once
    skipped_lines: int  # lines with text but no link


def scan_links(text: str) -> LinkScan:
    """Every link in `text`, and how many non-empty lines held none."""
    links: dict[str, None] = {}  # an ordered set
    skipped = 0
    for line in text.splitlines():
        found = [link for token in line.split() if (link := _as_link(token))]
        links.update(dict.fromkeys(found))
        skipped += bool(line.strip()) and not found
    return LinkScan(tuple(links), skipped)


def _as_link(token: str) -> str | None:
    """The link in `token` exactly as written (minus its wrapping), or None. urlsplit already
    did the hard part: a scheme only when it's valid scheme syntax (lower cased), and a host
    only after "scheme://"."""
    link = _trim(token)
    try:
        parts = urlsplit(link)
    except ValueError:  # e.g. an unbalanced "[" in what looked like a host
        return None
    if parts.scheme == "magnet":
        return link if parts.query else None
    if not parts.scheme or not parts.netloc or parts.scheme == "file":
        return None
    return link


def _trim(token: str) -> str:
    """Peel off the quotes, brackets and full stops around a link, but keep a closing bracket
    that belongs to it: https://en.wikipedia.org/wiki/Lava_(disambiguation)."""
    token = token.lstrip(_LEADING)
    while token:
        last = token[-1]
        unbalanced = last in _CLOSERS and token.count(_CLOSERS[last]) < token.count(last)
        if last not in _TRAILING and not unbalanced:
            break
        token = token[:-1]
    return token
