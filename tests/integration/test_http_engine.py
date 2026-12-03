# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 1 "Done when": the HTTP engine, driven only through CoreAPI.

1. A 1 GB file downloads over 8 connections, survives a kill -9 and resumes to a
   byte-identical result (a real process running the real app wiring; see crash_child.py).
2. Each simulated server failure ends the job with the right `ErrorKind`, a plain message and a
   suggested fix (D12).
3. Browser cookies never reach a different host on a redirect.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.core.api import CoreAPI
from moltrex.core.events import JobChanged
from moltrex.core.failures import EXPLAIN, ErrorKind
from moltrex.core.job import BrowserCookie, Job, JobState
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import Settings, with_changes
from tests.fakes import EventLog, MemoryJobStore
from tests.integration.crashing import Child, queue, wait_for_checkpoint
from tests.integration.proxies import closed_port
from tests.integration.server import FakeDns, MisbehavingServer

MiB = 1024 * 1024
GiB = 1024 * MiB
BLOCK = 64 * 1024


# --- 1. a gigabyte, eight connections, one kill -9 ----------------------------------------------


@pytest.fixture(scope="module")
def gigabyte() -> Iterator[bytearray]:
    """1 GiB in which every 64 KiB block starts with its own offset, so a block written to the
    wrong place can never match. Built in place: b"".join() would hold it twice at its peak,
    and os.urandom(1 GiB) is slow for no extra safety."""
    base = os.urandom(BLOCK)
    data = bytearray(GiB)
    view = memoryview(data)
    for offset in range(0, GiB, BLOCK):
        view[offset : offset + BLOCK] = base
        view[offset : offset + 8] = offset.to_bytes(8, "big")
    view.release()
    yield data
    del data


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(16 * MiB):
            digest.update(chunk)
    return digest.hexdigest()


def same_bytes(path: Path, data: bytearray, start: int, end: int) -> bool:
    """Compare a region of a file without reading it all into memory."""
    view = memoryview(data)
    with path.open("rb") as f:
        f.seek(start)
        for offset in range(start, end, 16 * MiB):
            piece = f.read(min(16 * MiB, end - offset))
            if piece != view[offset : offset + len(piece)]:
                return False
    return True


# 5 s here, but ~55 s on a Windows CI runner (a gigabyte written, fsynced, scanned by Defender and
# hashed), so the suite's 60 s limit cut it off once (2026-12-04). Still a limit: a real hang fails.
@pytest.mark.timeout(240)
async def test_a_gigabyte_over_8_connections_survives_kill_9_byte_identical(
    server: MisbehavingServer, tmp_path: Path, gigabyte: bytearray
) -> None:
    # Slow at first (8 x 6 MB/s), so the kill always lands mid-download, even where fsync is
    # slow and checkpoints are rare (CI runners); full speed again for the resume.
    url = server.url("cdn.test", server.add("ubuntu.iso", gigabyte))
    server.max_speed["ubuntu.iso"] = 6_000_000
    first = Child(tmp_path / "first.log")
    await first.start("add", url, "8")
    await wait_for_checkpoint(first, at_least=64 * MiB)
    assert server.peak["cdn.test"] >= 8, "it never had 8 connections going"
    assert await first.kill() != 0

    row = queue()[0]
    assert row.state == "running" and row.checkpoint is not None
    assert 64 * MiB <= row.claimed < GiB
    for start, _end, pos in row.checkpoint.segments:  # what the checkpoint claims is on disk
        assert same_bytes(row.part_path(), gigabyte, start, pos), f"bad bytes in segment {start}"
    before = len(server.requests_for("ubuntu.iso"))

    del server.max_speed["ubuntu.iso"]
    second = Child(tmp_path / "second.log")
    await second.start("resume")
    assert await second.finish() == 0, second.output()[-3000:]
    final = Path(row.target_dir or "") / "Disk images" / "ubuntu.iso"  # sorted (D30)
    assert final.stat().st_size == GiB
    assert sha256_of(final) == hashlib.sha256(gigabyte).hexdigest()
    restarts = [
        s for s in server.requests_for("ubuntu.iso")[before:]
        if s.header("Range") == "bytes=0-" and not s.header("If-Range")
    ]  # fmt: skip
    assert not restarts, "it started over instead of resuming"


# --- 2 + 3. through CoreAPI, in process ----------------------------------------------------------


@pytest.fixture
async def core(tmp_path: Path) -> AsyncIterator[tuple[CoreAPI, EventLog]]:
    limiter = HostLimiter(16)
    engine = HttpDownloader(limiter=limiter, resolver=FakeDns(), min_split=64 * 1024,
                            reconnect_delay=0.01)  # fmt: skip
    api = await CoreAPI.open(
        store=MemoryJobStore(),
        backends=[engine],
        settings=with_changes(Settings(), {"connections": {"retries": 0}}),  # fail fast
        save_settings=lambda s: None,
        system_downloads=tmp_path / "Downloads",
        limiter=limiter,
    )
    # Windows retries a refused connection's SYN for ~2 s, so four attempts at a dead port
    # take ~8 s there (milliseconds on Linux).
    log = EventLog(guard=30)
    api.subscribe(log)
    yield api, log
    await api.shutdown()


async def ended(log: EventLog, job: Job) -> Job:
    """Wait for `job` to finish one way or the other; return how it ended."""

    def last() -> Job | None:
        for event in reversed(log.of(JobChanged)):
            if event.job.id == job.id and event.job.state in (JobState.DONE, JobState.FAILED):
                return event.job
        return None

    await log.wait_for(lambda: last() is not None)
    result = last()
    assert result is not None
    return result


SMALL = os.urandom(2 * MiB)


@pytest.mark.parametrize(
    ("case", "kind"),
    [
        ("/status/401", ErrorKind.NEEDS_PASSWORD),
        ("/status/403", ErrorKind.NEEDS_SIGN_IN),
        ("/status/404", ErrorKind.NOT_FOUND),
        ("/status/410", ErrorKind.LINK_EXPIRED),
        ("/status/429", ErrorKind.SLOW_DOWN),
        ("/status/503", ErrorKind.SERVER_ERROR),
        ("/status/400", ErrorKind.HTTP_OTHER),
        ("/loop", ErrorKind.REDIRECT_LOOP),
        ("dns", ErrorKind.DNS),
        ("refused", ErrorKind.REFUSED),
        ("drops", ErrorKind.NETWORK),
        ("changed", ErrorKind.CHANGED),
        ("proxy", ErrorKind.PROXY),
    ],
)
async def test_each_server_failure_ends_with_the_right_error(
    core: tuple[CoreAPI, EventLog], server: MisbehavingServer, case: str, kind: ErrorKind
) -> None:
    api, log = core
    changes: dict[str, Any] = {}
    if case == "dns":
        url = "http://nowhere.invalid/file.bin"
    elif case == "refused":
        url = f"http://cdn.test:{closed_port()}/file.bin"
    elif case == "drops":
        # drop=0: every connection dies before a single byte. (Drops AFTER some bytes count as
        # progress, and a server that keeps making progress is flaky, not dead: D23.)
        url = server.url("cdn.test", server.add("d.bin", SMALL) + "?drop=0")
    elif case == "changed":
        url = server.url("cdn.test", server.add("c.bin", SMALL) + "?bps=4000000")
        server.new_versions["c.bin"] = (1, os.urandom(3 * MiB))
    elif case == "proxy":
        url = server.url("cdn.test", server.add("p.bin", SMALL))
        changes = {"proxy": {"mode": "manual", "url": f"socks5h://127.0.0.1:{closed_port()}"}}
    else:
        url = server.url("cdn.test", case)
    if changes:
        await api.update_settings(changes)
    failed = await ended(log, await api.add(url))
    assert failed.state is JobState.FAILED and failed.error is not None
    assert failed.error.kind is kind, failed.error
    assert failed.error.message == EXPLAIN[kind].message  # the table's words, not the backend's
    assert failed.error.action and failed.error.fix is EXPLAIN[kind].fix
    assert failed.error.detail  # the raw facts are kept for "Details"


@pytest.mark.linux  # Windows ignores read-only bits on folders
async def test_a_folder_moltrex_cant_write_to_says_so(
    core: tuple[CoreAPI, EventLog], server: MisbehavingServer, tmp_path: Path
) -> None:
    api, log = core
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        url = server.url("cdn.test", server.add("r.bin", SMALL))
        failed = await ended(log, await api.add(url, target_dir=str(locked)))
    finally:
        locked.chmod(0o700)
    assert failed.error is not None and failed.error.kind is ErrorKind.PERMISSION


async def test_cookies_never_reach_a_different_host_on_a_redirect(
    core: tuple[CoreAPI, EventLog], server: MisbehavingServer
) -> None:
    api, log = core
    github = BrowserCookie("user_session", "gh-secret", "github.test")
    cdn = BrowserCookie("cdn_auth", "cdn-secret", "cdn.test")
    final = server.url("cdn.test", server.add("release.zip", SMALL))
    url = server.url("github.test", "/r?to=" + final)
    done = await ended(log, await api.add(url, cookies=[github, cdn]))
    assert done.state is JobState.DONE

    def cookies_at(host: str) -> str:
        return " ".join(s.header("Cookie") or "" for s in server.seen_by(host))

    assert "gh-secret" in cookies_at("github.test") and "cdn-secret" not in cookies_at(
        "github.test"
    )
    assert "cdn-secret" in cookies_at("cdn.test") and "gh-secret" not in cookies_at("cdn.test")
