# SPDX-License-Identifier: GPL-3.0-or-later
"""Pause, maybe change the file on the server, resume: the result is always ONE version's bytes.

The scariest download-manager bug is the silent one: you pause, the site publishes a new build
of the same size, you resume, and you get the old build's first half glued to the new build's
second half. These tests pin down every way Moltrex notices (If-Range, ETag, Last-Modified,
size) and that it then restarts from zero instead of stitching.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.backends.http.checkpoint import Checkpoint
from moltrex.core.downloader import DownloadError, DownloadTask
from moltrex.core.job import RequestInfo
from moltrex.core.limits import HostLimiter
from moltrex.core.settings import Settings, with_changes
from tests.fakes import RecordingEvents
from tests.integration.server import FakeDns, MisbehavingServer, Seen

MiB = 1024 * 1024
OLD = os.urandom(3 * MiB)
NEW = os.urandom(3 * MiB)  # same size: only the validators can tell them apart


@pytest.fixture
async def engine() -> AsyncIterator[HttpDownloader]:
    dl = HttpDownloader(
        limiter=HostLimiter(16),
        resolver=FakeDns(),
        min_split=64 * 1024,
        checkpoint_every=0.05,
        reconnect_delay=0.01,
    )
    dl.configure(with_changes(Settings(), {"connections": {"per_download": 4}}))
    yield dl
    await dl.aclose()


def task(url: str, folder: Path, resume_state: bytes | None = None) -> DownloadTask:
    return DownloadTask("resume1234", url, folder, None, RequestInfo(), resume_state)


async def pause_midway(engine: HttpDownloader, url: str, folder: Path) -> bytes:
    """Start a (throttled) download, pause it after 1 MiB, return its last checkpoint.

    The connections get equal segments at equal speed, so they all finish at about the same
    moment, and without the throttle a fast machine is done before the pause lands. 1 MB/s
    per connection lets the 0.5 s flush report progress at ~2 of 3 MiB."""
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(task(url, folder), events))
    await events.reached(MiB)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert_partial(events.checkpoints[-1])
    return events.checkpoints[-1]


def assert_partial(state: bytes) -> None:
    """A pause that landed after the last byte isn't a pause midway: these tests would then
    test something else (the resume just renames). Fail loudly instead of passing by luck."""
    cp = Checkpoint.loads(state)
    assert cp is not None and cp.size is not None
    done = sum(pos - start for start, _end, pos in cp.segments)
    assert done < cp.size, "the pause came too late: the whole file was already in"


def after(server: MisbehavingServer, name: str, count: int) -> list[Seen]:
    """The requests for `name` after the first `count` (i.e. the ones the resume made)."""
    return server.requests_for(name)[count:]


def fresh_starts(requests: list[Seen]) -> list[Seen]:
    """Requests that start the download over: from byte 0 WITHOUT If-Range. (A resumed first
    segment can legitimately ask for bytes=0- too, when the pause beat its first disk write,
    but a resume always carries If-Range.)"""
    return [s for s in requests if s.header("Range") == "bytes=0-" and not s.header("If-Range")]


async def test_an_unchanged_file_resumes_where_it_stopped(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("cdn.test", server.add("same.bin", OLD) + "?bps=1000000")
    checkpoint = await pause_midway(engine, url, tmp_path)
    before = len(server.requests_for("same.bin"))

    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == OLD
    resumed = after(server, "same.bin", before)
    assert resumed[0].header("If-Range") == server.etag_of("same.bin")  # the strong ETag
    assert not fresh_starts(resumed)  # it really resumed


async def test_a_new_version_of_the_same_size_restarts_from_zero(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("cdn.test", server.add("v.bin", OLD) + "?bps=1000000")
    checkpoint = await pause_midway(engine, url, tmp_path)
    before = len(server.requests_for("v.bin"))
    server.files["v.bin"] = NEW  # the site published a new build

    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == NEW
    resumed = after(server, "v.bin", before)
    assert resumed[0].header("If-Range") and fresh_starts(resumed) == [resumed[1]]  # said no
    assert len(resumed) > 2  # and the new file still got several connections


async def test_a_cdn_that_ignores_if_range_is_caught_by_the_etag(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("cdn.test", server.add("i.bin", OLD) + "?bps=1000000&ignore_if_range=1")
    checkpoint = await pause_midway(engine, url, tmp_path)
    server.files["i.bin"] = NEW
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == NEW


async def test_weak_etags_fall_back_to_last_modified(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """If-Range can't carry a weak ETag (RFC 9110), so Last-Modified does the job."""
    url = server.url("cdn.test", server.add("w.bin", OLD) + "?bps=1000000&weak_etag=1")
    checkpoint = await pause_midway(engine, url, tmp_path)
    before = len(server.requests_for("w.bin"))
    server.files["w.bin"] = NEW
    server.modified["w.bin"] = "Wed, 02 Jan 2030 00:00:00 GMT"

    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == NEW
    assert after(server, "w.bin", before)[0].header("If-Range") == "Tue, 01 Jan 2030 00:00:00 GMT"


async def test_last_modified_alone_is_checked_when_the_server_ignores_if_range(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url(
        "cdn.test", server.add("m.bin", OLD) + "?bps=1000000&no_etag=1&ignore_if_range=1"
    )
    checkpoint = await pause_midway(engine, url, tmp_path)
    server.files["m.bin"] = NEW
    server.modified["m.bin"] = "Wed, 02 Jan 2030 00:00:00 GMT"
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == NEW


async def test_an_etag_match_wins_over_a_changed_last_modified(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """Some servers re-stamp Last-Modified on every deploy without changing the file. The ETag
    is the stronger promise, so a matching one keeps the resume."""
    url = server.url("cdn.test", server.add("t.bin", OLD) + "?bps=1000000&ignore_if_range=1")
    checkpoint = await pause_midway(engine, url, tmp_path)
    before = len(server.requests_for("t.bin"))
    server.modified["t.bin"] = "Wed, 02 Jan 2030 00:00:00 GMT"
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == OLD
    assert not fresh_starts(after(server, "t.bin", before))


async def test_a_change_while_downloading_stops_before_mixing_then_restarts(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """The new build lands between the probe and the extra connections: they send If-Range,
    get the whole new file back, and the run stops (retryably) instead of mixing builds. The
    scheduler's retry then resumes from the checkpoint, and If-Range sends it back to zero."""
    url = server.url("cdn.test", server.add("live.bin", OLD) + "?bps=1000000")
    server.new_versions["live.bin"] = (1, NEW)  # replaced right after the first request
    events = RecordingEvents()
    with pytest.raises(DownloadError) as info:
        await engine.download(task(url, tmp_path), events)
    assert info.value.error.kind == "changed" and info.value.retryable
    assert not (tmp_path / "live.bin").exists()

    result = await engine.download(task(url, tmp_path, events.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == NEW


async def test_without_any_validator_a_size_change_is_still_caught(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    url = server.url("cdn.test", server.add("n.bin", OLD) + "?bps=1000000&no_validators=1")
    checkpoint = await pause_midway(engine, url, tmp_path)
    bigger = NEW + b"more"
    server.files["n.bin"] = bigger
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == bigger


async def test_a_mid_download_change_on_a_cdn_that_ignores_if_range_never_mixes_builds(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """The extra connections get 206s of the NEW build. Only their ETag gives it away."""
    url = server.url("cdn.test", server.add("mix.bin", OLD) + "?bps=1000000&ignore_if_range=1")
    server.new_versions["mix.bin"] = (1, NEW)
    events = RecordingEvents()
    with pytest.raises(DownloadError) as info:
        await engine.download(task(url, tmp_path), events)
    assert info.value.error.kind == "changed"
    result = await engine.download(task(url, tmp_path, events.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == NEW


LOGIN_PAGE = b"<!doctype html><title>Sign in</title><p>Your session ran out.</p>"
HTML = {"Content-Type": "text/html; charset=utf-8"}


@pytest.mark.parametrize("query", ["", "&norange=1", "&nolength=1", "&ignore_if_range=1"])
async def test_a_login_page_instead_of_the_file_never_costs_the_partial_download(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path, query: str
) -> None:
    """A signed-out session often answers 200 with its sign-in page (D73). That's not a new
    version of the file: taking it for one would wipe gigabytes and save the page as the ISO.
    The link has expired, everything downloaded stays, and a working link carries on."""
    path = server.add("big.iso", OLD)
    checkpoint = await pause_midway(engine, server.url("cdn.test", path + "?bps=1000000"), tmp_path)
    server.files["big.iso"], server.headers["big.iso"] = LOGIN_PAGE, HTML

    events = RecordingEvents()
    expired = server.url("cdn.test", path + "?signed=old" + query)
    with pytest.raises(DownloadError) as info:
        await engine.download(task(expired, tmp_path, checkpoint), events)
    assert info.value.error.kind == "http_410" and not info.value.retryable
    assert "text/html" in info.value.error.detail
    assert not (tmp_path / "big.iso").exists()
    kept = events.checkpoints[-1] if events.checkpoints else checkpoint
    assert_partial(kept)

    server.files["big.iso"] = OLD
    del server.headers["big.iso"]
    before = len(server.requests_for("big.iso"))
    fresh = server.url("cdn.test", path + "?signed=new")
    result = await engine.download(task(fresh, tmp_path, kept), RecordingEvents())
    assert result.path.read_bytes() == OLD
    assert not fresh_starts(after(server, "big.iso", before))  # it carried on


async def test_a_web_page_that_really_changed_still_starts_over(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    server.headers["page.html"] = HTML
    url = server.url("cdn.test", server.add("page.html", OLD) + "?bps=1000000")
    checkpoint = await pause_midway(engine, url, tmp_path)
    server.files["page.html"] = NEW + b"<p>more</p>"
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == NEW + b"<p>more</p>"


async def test_a_file_the_server_wrongly_calls_a_web_page_still_resumes(
    engine: HttpDownloader, server: MisbehavingServer, tmp_path: Path
) -> None:
    """Its size is the one we know, so it's the file, whatever the server calls it."""
    server.headers["odd.iso"] = HTML
    url = server.url("cdn.test", server.add("odd.iso", OLD) + "?bps=1000000")
    checkpoint = await pause_midway(engine, url, tmp_path)
    before = len(server.requests_for("odd.iso"))
    result = await engine.download(task(url, tmp_path, checkpoint), RecordingEvents())
    assert result.path.read_bytes() == OLD
    assert not fresh_starts(after(server, "odd.iso", before))
