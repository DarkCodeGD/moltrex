# SPDX-License-Identifier: GPL-3.0-or-later
"""Which connection downloads which bytes: dynamic segment splitting, as pure logic.

Picture painting a long fence with friends. One friend starts at the left end. Each friend who
arrives takes the second half of the longest unpainted stretch someone is working on, and
whoever finishes early does the same again. Nobody stands idle while there's a long stretch
left, and nobody gets a stretch too short to be worth walking to (`min_split`).

Every segment covers `[start, end)` and tracks two cursors:

    start ........ pos ......... claimed ............ end
          written    in a write     not fetched yet
          to disk    buffer

`pos` only moves after bytes are safely written, so a checkpoint never claims data that isn't
on disk. Splits happen beyond `claimed`, so a split can never cut into bytes a connection has
already fetched. There's no I/O here: the engine moves the cursors, and the tests can pound on
the logic with thousands of random schedules.
"""

from __future__ import annotations

from dataclasses import dataclass

ALIGN = 4096  # split points land on page boundaries (kinder to the disk)


@dataclass
class Segment:
    start: int
    end: int | None  # None: size unknown (a single stream to EOF)
    pos: int  # first byte NOT yet safely written
    claimed: int  # first byte not yet received by the connection (>= pos)
    active: bool = False  # a connection is working on it

    @property
    def complete(self) -> bool:
        return self.end is not None and self.pos >= self.end

    @property
    def unclaimed(self) -> int:
        return 0 if self.end is None else max(0, self.end - self.claimed)


class SegmentPlan:
    def __init__(self, segments: list[Segment], *, size: int | None, min_split: int) -> None:
        if min_split < 1:
            raise ValueError("min_split must be positive")
        self.segments = sorted(segments, key=lambda s: s.start)
        self.size = size
        self.min_split = min_split

    @classmethod
    def fresh(cls, size: int | None, *, min_split: int) -> SegmentPlan:
        return cls([Segment(0, size, 0, 0)], size=size, min_split=min_split)

    @classmethod
    def restore(
        cls, ranges: list[tuple[int, int, int]], *, size: int, min_split: int
    ) -> SegmentPlan:
        """Rebuild from a checkpoint's [start, end, pos] triples (validated: they must tile
        exactly [0, size) with pos inside each segment). Raises ValueError otherwise."""
        segments = [Segment(a, b, p, p) for a, b, p in sorted(ranges)]
        cursor = 0
        for seg in segments:
            if seg.start != cursor or seg.end is None or not seg.start <= seg.pos <= seg.end:
                raise ValueError("checkpoint segments don't tile the file")
            cursor = seg.end
        if cursor != size:
            raise ValueError("checkpoint segments don't cover the file")
        return cls(segments, size=size, min_split=min_split)

    # --- connections taking work ---------------------------------------------------------------

    def claim(self) -> Segment | None:
        """Work for a connection that's free: a leftover unfinished segment first (after a
        resume), else half of the biggest stretch another connection still has ahead of it.
        None means "nothing worth splitting": the connection can hang up."""
        for seg in self.segments:
            if not seg.active and not seg.complete:
                seg.active = True
                seg.claimed = seg.pos  # whatever was buffered before is gone; refetch from pos
                return seg
        candidates = [s for s in self.segments if s.active and s.end is not None]
        if not candidates:
            return None
        victim = max(candidates, key=lambda s: s.unclaimed)
        if victim.unclaimed < 2 * self.min_split:
            return None
        assert victim.end is not None  # noqa: S101 - filtered above
        mid = victim.claimed + victim.unclaimed // 2
        mid -= mid % ALIGN
        mid = max(mid, victim.claimed + self.min_split)
        new = Segment(mid, victim.end, mid, mid, active=True)
        victim.end = mid
        self.segments.insert(self.segments.index(victim) + 1, new)
        return new

    def release(self, seg: Segment) -> None:
        """A connection stopped working on `seg` (finished, failed or cancelled)."""
        seg.active = False
        seg.claimed = seg.pos

    # --- progress --------------------------------------------------------------------------------

    @property
    def done(self) -> int:
        """Bytes safely on disk."""
        return sum(s.pos - s.start for s in self.segments)

    @property
    def complete(self) -> bool:
        return self.size is not None and all(s.complete for s in self.segments)

    def snapshot(self) -> list[tuple[int, int, int]]:
        """[start, end, pos] triples for a checkpoint, with neighbouring finished segments merged
        so a long download doesn't grow an ever-longer list."""
        out: list[tuple[int, int, int]] = []
        for s in self.segments:
            if s.end is None:
                continue
            if out and s.complete and out[-1][1] == s.start and out[-1][2] == out[-1][1]:
                out[-1] = (out[-1][0], s.end, s.end)
            else:
                out.append((s.start, s.end, s.pos))
        return out
