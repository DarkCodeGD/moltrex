# SPDX-License-Identifier: GPL-3.0-or-later
"""kill -9 mid-download, start again: the download resumes and the file is byte-identical.

A real process runs the real app wiring (SQLite queue, core thread, scheduler, HTTP engine)
and gets killed with no chance to clean up. What survives is whatever reached the queue file
and the .part file, and that's exactly what these tests check.
"""

from __future__ import annotations

import os
from pathlib import Path

from tests.integration.crashing import Child, queue, wait_for_checkpoint, wait_until_queued
from tests.integration.server import MisbehavingServer

MiB = 1024 * 1024
DATA = os.urandom(48 * MiB)


def fresh_starts(server: MisbehavingServer, name: str, after: int) -> list[str | None]:
    """Requests after the first `after` that start over from byte 0 (a resume carries If-Range)."""
    return [
        s.header("Range")
        for s in server.requests_for(name)[after:]
        if s.header("Range") == "bytes=0-" and not s.header("If-Range")
    ]


async def test_kill_9_mid_download_then_resume_gives_a_byte_identical_file(
    server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("cdn.test", server.add("big.iso", DATA) + "?bps=3000000")
    first = Child(tmp_path / "first.log")
    await first.start("add", url)
    row = await wait_for_checkpoint(first, at_least=8 * MiB)
    assert await first.kill() != 0

    # --- what survived the crash ----------------------------------------------------------
    row = queue()[0]  # re-read: checkpoints may have landed between the poll and the kill
    assert row.state == "running"  # it died mid-download; nobody got to update the state
    assert row.organise  # still to be sorted when it finishes, and the queue file knows it
    assert row.checkpoint is not None and 8 * MiB <= row.claimed < len(DATA)
    part = row.part_path().read_bytes()
    for start, _end, pos in row.checkpoint.segments:  # every claimed byte is really there
        assert part[start:pos] == DATA[start:pos], f"segment at {start} claims bytes it lacks"
    before = len(server.requests_for("big.iso"))

    # --- the next start resumes it -----------------------------------------------------------
    second = Child(tmp_path / "second.log")
    await second.start("resume")
    assert await second.finish() == 0, second.output()[-3000:]
    done = queue()[0]
    assert done.state == "done" and not done.organise
    assert done.target_dir == str(Path(row.target_dir or "") / "Disk images")  # sorted (D30)
    assert (Path(done.target_dir or "") / "big.iso").read_bytes() == DATA
    assert not row.part_path().exists()
    assert not fresh_starts(server, "big.iso", before), "it started over instead of resuming"


async def test_a_kill_before_the_first_checkpoint_just_starts_over(
    server: MisbehavingServer, tmp_path: Path
) -> None:
    """Nothing checkpointed yet: no resume point, but still a correct file in the end."""
    url = server.url("cdn.test", server.add("early.bin", DATA[: 4 * MiB]) + "?bps=500000")
    first = Child(tmp_path / "first.log")
    await first.start("add", url)
    await wait_until_queued(first)
    await first.kill()

    second = Child(tmp_path / "second.log")
    await second.start("resume")
    assert await second.finish() == 0, second.output()[-3000:]
    row = queue()[0]
    assert (Path(row.target_dir or "") / "early.bin").read_bytes() == DATA[: 4 * MiB]
    assert Path(row.target_dir or "").name == "Other"  # .bin isn't a type Moltrex sorts
