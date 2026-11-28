# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP engine's resume data: what's written where, and how to tell the file is the same.

It's opaque to everyone else (D5): the scheduler stores these bytes and hands them back. The
format is versioned JSON, small and human-readable for bug reports. It holds no cookies, no
credentials and no URL (golden rule 4). A resume always starts again from the job's own URL,
because a signed CDN redirect target is often only valid for minutes.

    {"v": 1, "part": "big.iso.3f2a9c1e.part", "size": 5368709120, "resumable": true,
     "etag": "\\"abc\\"", "last_modified": "...", "segments": [[0, 2684354560, 1048576], ...]}

`etag` and `last_modified` are recorded now and checked on resume in Round D (pause/resume with
validation).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, cast

VERSION = 1


@dataclass(frozen=True, slots=True)
class Checkpoint:
    part: str  # the .part file's name inside the download folder
    size: int | None
    resumable: bool
    etag: str | None = None
    last_modified: str | None = None
    segments: tuple[tuple[int, int, int], ...] = ()

    def dumps(self) -> bytes:
        return json.dumps(
            {
                "v": VERSION,
                "part": self.part,
                "size": self.size,
                "resumable": self.resumable,
                "etag": self.etag,
                "last_modified": self.last_modified,
                "segments": [list(s) for s in self.segments],
            },
            separators=(",", ":"),
        ).encode()

    @classmethod
    def loads(cls, raw: bytes | None) -> Checkpoint | None:
        """Parse a checkpoint, or None if it's missing, from another version, or damaged. A bad
        checkpoint means "start over", never a crash."""
        if not raw:
            return None
        try:
            data = cast("dict[str, Any]", json.loads(raw))
            if data.get("v") != VERSION:
                return None
            part = data["part"]
            if not isinstance(part, str) or not part or "/" in part or "\\" in part:
                return None  # a part name must stay inside the download folder
            segments = tuple(
                (int(a), int(b), int(p)) for a, b, p in cast("list[list[int]]", data["segments"])
            )
            size = data["size"]
            return cls(
                part=part,
                size=int(size) if size is not None else None,
                resumable=bool(data["resumable"]),
                etag=data.get("etag"),
                last_modified=data.get("last_modified"),
                segments=segments,
            )
        except (ValueError, KeyError, TypeError):
            return None
