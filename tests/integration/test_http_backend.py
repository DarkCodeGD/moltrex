# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP engine against the misbehaving server: every way servers go wrong, offline.

(The Phase 1 "Done when" test, `test_http_engine.py`, drives the same engine through CoreAPI
with a 1 GB file and a real kill -9; see also test_crash_safety.py and test_resume_validation.py.)
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from moltrex.backends.http import HttpDownloader
from moltrex.backends.http.checkpoint import Checkpoint
from moltrex.core.clock import SystemClock
from moltrex.core.downloader import DownloadError, DownloadTask
from moltrex.core.failures import ErrorKind
from moltrex.core.job import RequestInfo
from moltrex.core.limits import HostLimiter, SpeedLimiter
from moltrex.core.settings import Settings, with_changes
from tests import contract
from tests.fakes import RecordingEvents
from tests.integration.server import FakeDns, MisbehavingServer, PeakLimiter

KiB, MiB = 1024, 1024 * 1024
DATA = os.urandom(4 * MiB)  # random: a misplaced byte range can't accidentally match

MakeTask = Callable[..., DownloadTask]


# Slow enough to pause midway on a cramped CI runner: 8 connections get equal 512 KiB segments
# and finish together, so progress must come from the 0.5 s flush (~2 of 4 MiB by then).
PAUSABLE = "?bps=500000"


def settings(per_download: int = 8, per_host: int = 16) -> Settings:
    return with_changes(
        Settings(), {"connections": {"per_download": per_download, "per_host": per_host}}
    )


@pytest.fixture
async def engine() -> AsyncIterator[HttpDownloader]:
    dl = HttpDownloader(
        limiter=HostLimiter(16),
        resolver=FakeDns(),
        min_split=64 * KiB,  # small, so a 4 MiB file really fans out
        checkpoint_every=0.05,
        reconnect_delay=0.01,
    )
    dl.configure(settings())
    yield dl
    await dl.aclose()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    d = tmp_path / "dl"
    d.mkdir()
    return d


@pytest.fixture
def make_task(folder: Path) -> MakeTask:
    def factory(
        url: str, resume_state: bytes | None = None, filename: str | None = None
    ) -> DownloadTask:
        return DownloadTask(
            job_id="job1234567890",
            url=url,
            dest_dir=folder,
            filename=filename,
            request=RequestInfo(),
            resume_state=resume_state,
        )

    return factory


def ranges_requested(server: MisbehavingServer, name: str) -> list[str | None]:
    return [s.header("Range") for s in server.requests_for(name)]


# --- the happy path, and the D5 contract ----------------------------------------------------------


async def test_downloads_over_many_connections_byte_identical(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("cdn.test", server.add("big.bin", DATA))
    events = RecordingEvents()
    result = await engine.download(make_task(url), events)
    assert result.path.name == "big.bin" and result.path.read_bytes() == DATA
    assert len(ranges_requested(server, "big.bin")) >= 4  # it fanned out
    assert all(s.header("Accept-Encoding") == "identity" for s in server.requests_for("big.bin"))
    _name, size, caps = events.metadata_calls[0]
    assert size == len(DATA) and caps.resumable and caps.multi_connection and caps.known_size
    assert not list(result.path.parent.glob("*.part"))


async def test_contract_completes(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("cdn.test", server.add("c.bin", DATA))
    await contract.check_completes(engine, lambda rs: make_task(url, rs), DATA)


async def test_contract_sorts_into_its_type_folder(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("cdn.test", server.add("s.iso", DATA))
    await contract.check_sorts_into_its_type_folder(engine, lambda rs: make_task(url, rs), DATA)


async def test_contract_pause_and_resume(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("cdn.test", server.add("p.bin", DATA) + PAUSABLE)
    await contract.check_pause_and_resume(
        engine, lambda rs: make_task(url, rs), DATA, pause_after=MiB
    )


async def test_contract_discard(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    url = server.url("cdn.test", server.add("d.bin", DATA) + PAUSABLE)
    await contract.check_discard_removes_partial_data(
        engine, lambda rs: make_task(url, rs), pause_after=256 * KiB, folder=folder
    )


async def test_a_checkpoint_never_claims_bytes_that_arent_on_disk(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    """Golden rule 3: every [start, pos) a checkpoint reports holds the real bytes."""
    url = server.url("cdn.test", server.add("k.bin", DATA) + "?bps=1500000")
    events = RecordingEvents()
    task = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(2 * MiB)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for raw in events.checkpoints:
        cp = Checkpoint.loads(raw)
        assert cp is not None
        on_disk = (folder / cp.part).read_bytes()
        for start, _end, pos in cp.segments:
            assert on_disk[start:pos] == DATA[start:pos], f"checkpoint lies about {start}-{pos}"


async def test_pausing_leaves_a_checkpoint_of_everything_written(
    server: MisbehavingServer, make_task: MakeTask
) -> None:
    """The exit checkpoint (not just a periodic one) covers every byte written before pause."""
    engine = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), min_split=64 * KiB,
                            checkpoint_every=3600)  # fmt: skip
    engine.configure(settings())
    url = server.url("cdn.test", server.add("e.bin", DATA) + "?bps=1500000")
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(MiB)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    await engine.aclose()
    last = Checkpoint.loads(events.checkpoints[-1])
    assert last is not None
    assert sum(pos - start for start, _end, pos in last.segments) == events.last_done


# --- servers that misbehave -----------------------------------------------------------------------


async def test_no_range_support_falls_back_to_one_connection(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("old.test", server.add("n.bin", DATA) + "?norange=1")
    events = RecordingEvents()
    result = await engine.download(make_task(url), events)
    assert result.path.read_bytes() == DATA
    assert len(server.requests_for("n.bin")) == 1
    assert not events.metadata_calls[0][2].resumable


async def test_dropped_connections_reconnect_just_their_segment(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("flaky.test", server.add("f.bin", DATA) + "?drop=200000&drop_times=3")
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.read_bytes() == DATA


async def test_a_no_range_server_that_drops_once_restarts_from_zero(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("old.test", server.add("o.bin", DATA) + "?norange=1&drop=300000&drop_times=1")
    events = RecordingEvents()
    result = await engine.download(make_task(url), events)
    assert result.path.read_bytes() == DATA and len(server.requests_for("o.bin")) == 2


async def test_a_flaky_server_that_keeps_making_progress_finishes(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """Six drops on one connection is past RECONNECTS, but each one moved forward: keep going.

    Throttled on purpose: over loopback an unthrottled server delivers 300 KB and hangs up before
    we've read any of it, and aiohttp discards buffered bytes once the connection errors, so
    progress per attempt would be luck. At a real-network pace a drop costs one chunk at most."""
    engine.configure(settings(per_download=1))
    data = DATA[: 2 * MiB]
    url = server.url(
        "flaky.test", server.add("p6.bin", data) + "?drop=300000&drop_times=6&bps=8000000"
    )
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.read_bytes() == data
    assert len(server.requests_for("p6.bin")) == 7  # 6 drops, then the rest in one go


async def test_the_file_changing_mid_download_is_caught_not_stitched(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    """The connection drops; by the time it reconnects, a new release replaced the file."""
    engine.configure(settings(per_download=1))
    url = server.url("cdn.test", server.add("m.bin", DATA) + "?drop=1500000&drop_times=1")
    server.new_versions["m.bin"] = (1, os.urandom(5 * MiB))
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind == "changed" and info.value.retryable
    assert not (folder / "m.bin").exists()


async def test_a_server_that_always_drops_fails_retryably(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("dead.test", server.add("x.bin", DATA) + "?norange=1&drop=1000")
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.retryable and info.value.error.kind == "network"


async def test_a_lying_length_never_produces_a_wrong_file(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    """Content-Length claims more than is sent. That's indistinguishable from a truncated
    transfer, and aiohttp discards already-buffered bytes once the connection errors, so how
    far each attempt gets is timing-dependent. What must ALWAYS hold: the result is the right
    file, or a retryable "connection dropped" with no file at all. Never padding, never a mix."""
    url = server.url("liar.test", server.add("l.bin", DATA) + "?lie=5000")
    try:
        result = await engine.download(make_task(url), RecordingEvents())
    except DownloadError as exc:
        assert exc.retryable and exc.error.kind == "network"
        assert not (folder / "l.bin").exists()
    else:
        assert result.path.read_bytes() == DATA


async def test_a_lying_length_without_ranges_fails_instead_of_padding(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    url = server.url("liar.test", server.add("l2.bin", DATA) + "?lie=5000&norange=1")
    with pytest.raises(DownloadError):
        await engine.download(make_task(url), RecordingEvents())
    assert not (folder / "l2.bin").exists()  # never a file with 5000 bytes of zeros at the end


async def test_unknown_length_streams_to_eof(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("x.test", server.add("u.bin", DATA) + "?nolength=1&norange=1")
    events = RecordingEvents()
    result = await engine.download(make_task(url), events)
    assert result.path.read_bytes() == DATA and result.size == len(DATA)
    assert events.metadata_calls[0][1] is None  # the size wasn't known up front


async def test_content_encoding_is_never_undone(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """A .gz served with Content-Encoding: gzip is saved exactly as sent."""
    url = server.url("x.test", server.add("a.tar.gz", DATA) + "?gzip=1")
    result = await engine.download(make_task(url), RecordingEvents())
    saved = result.path.read_bytes()
    assert saved[:2] == b"\x1f\x8b" and gzip.decompress(saved) == DATA


@pytest.mark.parametrize(
    ("code", "kind", "retryable"),
    [(404, "http_404", False), (403, "http_403", False), (410, "http_410", False),
     (503, "http_5xx", True), (429, "http_429", True)],
)  # fmt: skip
async def test_http_errors_become_plain_errors(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    code: int,
    kind: str,
    retryable: bool,
) -> None:
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(server.url("x.test", f"/status/{code}")), RecordingEvents())
    assert info.value.error.kind == kind and info.value.retryable is retryable
    assert info.value.error.message.endswith(".")  # a sentence, not a stack trace


async def test_an_unreachable_server_is_a_network_error(
    engine: HttpDownloader, make_task: MakeTask
) -> None:
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task("http://down.test:1/x.bin"), RecordingEvents())
    assert info.value.retryable and info.value.error.kind in ("refused", "network")


# --- limits, names, redirects ---------------------------------------------------------------------


async def test_connections_per_download_follows_settings(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    engine.configure(settings(per_download=1))
    url = server.url("cdn.test", server.add("one.bin", DATA))
    await engine.download(make_task(url), RecordingEvents())
    assert len(server.requests_for("one.bin")) == 1


async def test_the_per_website_cap_holds_across_downloads(
    server: MisbehavingServer, folder: Path
) -> None:
    limiter = PeakLimiter(3)
    engine = HttpDownloader(limiter=limiter, resolver=FakeDns(), min_split=64 * KiB)
    engine.configure(settings())
    server.add("a.bin", DATA)
    server.add("b.bin", DATA)

    def task(name: str) -> DownloadTask:
        url = server.url("cdn.test", f"/f/{name}?bps=4000000")
        return DownloadTask(f"job-{name}", url, folder, None, RequestInfo(), None)

    try:
        results = await asyncio.gather(
            engine.download(task("a.bin"), RecordingEvents()),
            engine.download(task("b.bin"), RecordingEvents()),
        )
    finally:
        await engine.aclose()
    assert all(r.path.read_bytes() == DATA for r in results)
    assert limiter.peak == {"cdn.test": 3}  # 16 wanted (2 x 8); the cap held them to 3
    assert len(server.requests_for("a.bin")) + len(server.requests_for("b.bin")) > 3


async def test_existing_files_are_never_overwritten(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    (folder / "report.tar.gz").write_bytes(b"mine")
    url = server.url("x.test", server.add("report.tar.gz", DATA))
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.name == "report (1).tar.gz"
    assert (folder / "report.tar.gz").read_bytes() == b"mine"


async def test_redirects_are_followed_and_the_final_url_names_the_file(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    final = server.url("cdn.test", server.add("release-1.0.zip", DATA))
    start = server.url("github.test", f"/r?to={final}")
    result = await engine.download(make_task(start), RecordingEvents())
    assert result.path.name == "release-1.0.zip" and result.path.read_bytes() == DATA


async def test_the_servers_content_disposition_names_the_file(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    """GitHub-style: an opaque URL, the real name in the header. The .part is named after it
    from the first byte, and the core hears the name before the download finishes."""
    path = server.add("9f8e7d", DATA)
    server.headers["9f8e7d"] = {
        "Content-Disposition": 'attachment; filename="fallback.iso"; '
        "filename*=UTF-8''Fedora%E2%80%91KDE%2041.iso"
    }
    url = server.url("cdn.test", path + "?bps=4000000")
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(256 * KiB)
    assert [p.name for p in folder.glob("*.part")] == ["Fedora\u2011KDE 41.iso.job12345.part"]
    result = await running
    assert result.path.name == "Fedora\u2011KDE 41.iso" and result.path.read_bytes() == DATA
    assert events.metadata_calls[0][0] == "Fedora\u2011KDE 41.iso"


async def test_a_paused_download_resumes_under_the_same_name(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    path = server.add("opaque", DATA)
    server.headers["opaque"] = {"Content-Disposition": 'attachment; filename="My: Report?.pdf"'}
    url = server.url("cdn.test", path + "?bps=4000000")
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(256 * KiB)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    named = events.metadata_calls[0][0]
    assert named == "My_ Report_.pdf"
    # the scheduler hands the stored name back; sanitising it again must change nothing
    resumed = await engine.download(
        make_task(url, events.checkpoints[-1], filename=named), RecordingEvents()
    )
    assert resumed.path.name == "My_ Report_.pdf" and resumed.path.read_bytes() == DATA


async def test_a_nameless_url_gets_its_extension_from_the_content_type(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    path = server.add("get", DATA)
    server.headers["get"] = {"Content-Type": "application/pdf"}
    result = await engine.download(make_task(server.url("cdn.test", path)), RecordingEvents())
    assert result.path.name == "get.pdf"


async def test_downloads_finishing_under_one_name_never_overwrite_each_other(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    files = {f"v{i}": os.urandom(256 * KiB) for i in range(6)}
    for name, data in files.items():
        server.add(name, data)
        server.headers[name] = {"Content-Disposition": 'attachment; filename="setup.exe"'}
    tasks = [
        DownloadTask(f"{i:02d}abcdef1234", server.url("cdn.test", f"/f/{name}"), folder, None,
                     RequestInfo(), None)
        for i, name in enumerate(files)
    ]  # fmt: skip
    results = await asyncio.gather(*(engine.download(t, RecordingEvents()) for t in tasks))
    assert len({r.path for r in results}) == 6
    assert sorted(r.path.read_bytes() for r in results) == sorted(files.values())
    assert sorted(p.name for p in folder.iterdir())[:2] == ["setup (1).exe", "setup (2).exe"]


async def test_a_chosen_filename_wins(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("x.test", server.add("ugly-name-123", DATA))
    result = await engine.download(make_task(url, filename="nice.iso"), RecordingEvents())
    assert result.path.name == "nice.iso"


# --- resuming when the world changed --------------------------------------------------------------


async def _pause_midway(
    engine: HttpDownloader, task: DownloadTask, at: int = MiB
) -> RecordingEvents:
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(task, events))
    await events.reached(at)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    cp = Checkpoint.loads(events.checkpoints[-1])
    assert cp is not None and cp.size is not None
    done = sum(pos - start for start, _end, pos in cp.segments)
    assert done < cp.size, "the pause came too late: the whole file was already in"
    return events


async def test_resume_restarts_from_zero_when_the_size_changed(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    url = server.url("cdn.test", server.add("v.bin", DATA) + PAUSABLE)
    first = await _pause_midway(engine, make_task(url))
    new_version = os.urandom(3 * MiB)
    server.files["v.bin"] = new_version
    result = await engine.download(make_task(url, first.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == new_version  # never a stitched mix of the two


async def test_resume_restarts_when_the_server_stopped_supporting_ranges(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    path = server.add("s.bin", DATA)
    first = await _pause_midway(engine, make_task(server.url("cdn.test", path + PAUSABLE)))
    url = server.url("cdn.test", path + "?norange=1")
    result = await engine.download(make_task(url, first.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == DATA


async def test_a_crash_after_the_last_byte_just_finishes(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    """All bytes on disk, only the rename missing: no network needed at all."""
    (folder / "done.bin.job12345.part").write_bytes(DATA)
    cp = Checkpoint(
        "done.bin.job12345.part", len(DATA), True, None, None, ((0, len(DATA), len(DATA)),)
    )
    url = server.url("cdn.test", server.add("done.bin", DATA))
    result = await engine.download(make_task(url, cp.dumps()), RecordingEvents())
    assert result.path.name == "done.bin" and result.path.read_bytes() == DATA
    assert server.requests_for("done.bin") == []


async def test_a_missing_part_file_starts_over(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    url = server.url("cdn.test", server.add("gone.bin", DATA) + PAUSABLE)
    first = await _pause_midway(engine, make_task(url))
    for part in folder.glob("*.part"):
        part.unlink()  # the user tidied the Downloads folder
    result = await engine.download(make_task(url, first.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == DATA


async def test_every_checkpoint_comes_right_after_an_fsync(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """kill -9 keeps the page cache, so only a power cut would show a missing fsync. This pins
    the ordering instead: the .part is fsynced before each checkpoint goes out."""
    import moltrex.backends.http.engine as engine_module

    order: list[str] = []
    real_fsync = engine_module._fsync  # pyright: ignore[reportPrivateUsage]

    def spy_fsync(path: Path) -> None:
        real_fsync(path)
        order.append("fsync")

    two_out = asyncio.Event()

    class Events(RecordingEvents):
        def checkpoint(self, state: bytes) -> None:
            order.append("checkpoint")
            super().checkpoint(state)
            if order.count("checkpoint") >= 2:
                two_out.set()

    monkeypatch.setattr(engine_module, "_fsync", spy_fsync)
    # ?bps= is per connection: 100 kB/s on each of the engine's connections still leaves
    # several seconds, room for two periodic checkpoints even where an fsync takes a second
    # (Windows CI runners). We wait for the checkpoints themselves, not a byte count.
    url = server.url("cdn.test", server.add("fs.bin", DATA) + "?bps=100000")
    events = Events()
    running = asyncio.create_task(engine.download(make_task(url), events))
    waiting = asyncio.ensure_future(two_out.wait())
    await asyncio.wait({waiting, running}, timeout=60, return_when=asyncio.FIRST_COMPLETED)
    waiting.cancel()
    assert two_out.is_set(), f"no two periodic checkpoints before the end: {order}"
    assert not running.done(), "the download finished first: throttle it harder"
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert order.count("checkpoint") >= 3  # two periodic ones and the exit one
    assert all(
        i > 0 and order[i - 1] == "fsync" for i, step in enumerate(order) if step == "checkpoint"
    )


async def test_checkpoints_stay_in_order_when_fsyncs_take_random_time(
    server: MisbehavingServer, make_task: MakeTask, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ticker and the first write both checkpoint, and fsyncs take random time (as on a
    busy disk, or Windows CI). Each checkpoint must still follow its own fsync directly, and
    what they claim must only move forward."""
    import random

    import moltrex.backends.http.engine as engine_module

    order: list[str] = []
    real_fsync = engine_module._fsync  # pyright: ignore[reportPrivateUsage]

    def slow_random_fsync(path: Path) -> None:
        time.sleep(random.uniform(0, 0.01))
        real_fsync(path)
        order.append("fsync")

    class Events(RecordingEvents):
        def checkpoint(self, state: bytes) -> None:
            order.append("checkpoint")
            super().checkpoint(state)

    monkeypatch.setattr(engine_module, "_fsync", slow_random_fsync)
    engine = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), min_split=64 * KiB,
                            checkpoint_every=0.0001)  # fmt: skip
    engine.configure(settings())
    try:
        for n in range(20):  # many starts: the overlap is at each first write
            url = server.url("cdn.test", server.add(f"o{n}.bin", DATA[:MiB]) + "?bps=2000000")
            events = Events()
            await engine.download(make_task(url, filename=f"o{n}.bin"), events)
            claimed = [
                sum(pos - start for start, _end, pos in cp.segments)
                for cp in map(Checkpoint.loads, events.checkpoints)
                if cp is not None
            ]
            assert claimed == sorted(claimed), "a checkpoint went backwards"
    finally:
        await engine.aclose()
    assert all(
        i > 0 and order[i - 1] == "fsync" for i, step in enumerate(order) if step == "checkpoint"
    )


async def test_a_cancelled_caller_waits_for_its_disk_job_to_finish() -> None:
    """Pausing mid-fsync must not leave a thread holding the .part open: Windows then refuses
    to rename it ("used by another process") and the download fails at 100%."""
    import threading

    engine = HttpDownloader(limiter=HostLimiter(1))
    started, finished = threading.Event(), threading.Event()

    def slow_disk_job() -> None:
        started.set()
        time.sleep(0.3)
        finished.set()

    try:
        caller = asyncio.create_task(engine.disk(slow_disk_job))
        await asyncio.to_thread(started.wait)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert finished.is_set(), "the cancellation went on while the disk job still ran"
    finally:
        await engine.aclose()


# --- room on the drive (D32) --------------------------------------------------------------------


async def test_a_drive_without_room_fails_before_downloading(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import moltrex.backends.http.engine as engine_module

    monkeypatch.setattr(engine_module.disks, "free_bytes", lambda f: len(DATA) + MiB)  # no spare
    url = server.url("cdn.test", server.add("big.bin", DATA) + "?bps=2000000")
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind is ErrorKind.DISK_FULL and not info.value.retryable
    assert "free" in info.value.error.detail
    assert not list(folder.iterdir())  # not even an empty .part
    assert len(server.requests_for("big.bin")) == 1  # just the probe, cut short


async def test_a_file_too_big_for_a_fat32_stick_fails_before_downloading(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import moltrex.backends.http.engine as engine_module

    monkeypatch.setattr(engine_module.disks, "max_file_size", lambda f: MiB)  # "4 GB", scaled
    monkeypatch.setattr(engine_module.disks, "filesystem_type", lambda f: "vfat")
    url = server.url("cdn.test", server.add("ubuntu.iso", DATA))
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind is ErrorKind.TOO_BIG_FOR_DRIVE and not info.value.retryable
    assert "vfat" in info.value.error.detail
    assert not list(folder.iterdir())


async def test_a_drive_that_fills_up_meanwhile_is_reported_at_once(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another program took the space between the check and the reservation."""
    import errno

    import moltrex.backends.http.engine as engine_module

    def full(fd: int, size: int) -> bool:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(engine_module.disks, "reserve", full)
    url = server.url("cdn.test", server.add("f.bin", DATA))
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind is ErrorKind.DISK_FULL
    assert not list(folder.iterdir())


async def test_an_unknown_size_is_never_refused_up_front(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import moltrex.backends.http.engine as engine_module

    monkeypatch.setattr(engine_module.disks, "free_bytes", lambda f: 0)  # can't know: don't guess
    url = server.url("cdn.test", server.add("stream.bin", DATA) + "?nolength=1&norange=1")
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.read_bytes() == DATA


@pytest.mark.linux
async def test_a_download_really_owns_its_space_from_the_start(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, folder: Path
) -> None:
    url = server.url("cdn.test", server.add("r.bin", DATA) + "?bps=1000000")
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(64 * KiB)
    (part,) = folder.glob("*.part")
    assert part.stat().st_blocks * 512 >= len(DATA)  # reserved, not sparse
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running


# --- the total speed limit (D34) ----------------------------------------------------------------


def limited(kib_per_s: int) -> Settings:
    return with_changes(settings(), {"speed": {"limit_kib_per_s": kib_per_s}})


async def test_the_speed_limit_holds_across_connections_and_downloads(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    """Two downloads x 8 connections, one total limit: 4 MiB at 2 MiB/s is ~2 s, never ~0.1."""
    engine.configure(limited(2048))
    urls = [server.url("cdn.test", server.add(f"s{i}.bin", DATA[: 2 * MiB])) for i in range(2)]
    tasks = [
        DownloadTask(f"{i}spdlimit000", url, folder, None, RequestInfo(), None)
        for i, url in enumerate(urls)
    ]
    loop = asyncio.get_running_loop()
    began = loop.time()
    results = await asyncio.gather(*(engine.download(t, RecordingEvents()) for t in tasks))
    elapsed = loop.time() - began
    assert all(r.path.read_bytes() == DATA[: 2 * MiB] for r in results)
    assert 1.5 <= elapsed <= 5.0, elapsed  # 2 s minus the 0.25 s burst; slack for slow CI


async def test_lifting_the_limit_speeds_up_a_running_download(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    engine.configure(limited(256))  # 4 MiB at 256 KiB/s would take 16 s
    url = server.url("cdn.test", server.add("lift.bin", DATA))
    events = RecordingEvents()
    loop = asyncio.get_running_loop()
    began = loop.time()
    running = asyncio.create_task(engine.download(make_task(url), events))
    await events.reached(128 * KiB)
    engine.configure(settings())  # unlimited, mid-download
    result = await running
    assert result.path.read_bytes() == DATA
    assert loop.time() - began < 5.0  # nowhere near the 16 s the old limit implied


async def test_a_slow_download_shows_progress_within_a_second(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """8 connections at 16 KB/s each would fill a 1 MiB write buffer in a minute: progress
    must not wait for that."""
    url = server.url("cdn.test", server.add("slow.bin", DATA) + "?bps=16000")
    events = RecordingEvents()
    running = asyncio.create_task(engine.download(make_task(url), events))
    try:
        await asyncio.wait_for(events.reached(8 * KiB), timeout=2.0)
    finally:
        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running


async def test_the_setting_is_in_kib_per_second() -> None:
    engine = HttpDownloader(limiter=HostLimiter(1))
    try:
        engine.configure(limited(100))
        assert engine.speed.rate == 100 * 1024
        engine.configure(settings())
        assert engine.speed.rate == 0  # 0 = unlimited
    finally:
        await engine.aclose()


async def test_checkpointing_has_stopped_before_the_final_move(
    server: MisbehavingServer, make_task: MakeTask, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkpoint fsync holds the .part open; Windows then refuses to drop the .part name
    (WinError 32) and the download failed at 100% (Windows CI caught it). Checked here on every
    OS: while the final move runs, no fsync is running or starts. The move is held open for
    30 ms, so a ticker that's still alive (one fsync every few ms) always shows up."""
    import threading

    import moltrex.backends.http.engine as engine_module

    lock = threading.Lock()
    inflight, placing, clashes = [0], [False], []
    real_fsync, real_place = engine_module._fsync, engine_module.naming.place  # pyright: ignore[reportPrivateUsage]

    def watched_fsync(path: Path) -> None:
        with lock:
            inflight[0] += 1
            if placing[0]:
                clashes.append(f"fsync started during the move of {path.name}")
        try:
            time.sleep(0.005)
            real_fsync(path)
        finally:
            with lock:
                inflight[0] -= 1

    def watched_place(part: Path, name: str, rules: object = None) -> Path:
        with lock:
            if inflight[0]:  # finalise's own fsync has already ended here
                clashes.append(f"fsync still running when {part.name} was moved")
            placing[0] = True
        try:
            time.sleep(0.03)
            return real_place(part, name, rules)  # type: ignore[arg-type]
        finally:
            with lock:
                placing[0] = False

    monkeypatch.setattr(engine_module, "_fsync", watched_fsync)
    monkeypatch.setattr(engine_module.naming, "place", watched_place)
    engine = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), min_split=64 * KiB,
                            checkpoint_every=0.0001)  # fmt: skip
    engine.configure(settings())
    try:
        for n in range(5):
            url = server.url("cdn.test", server.add(f"m{n}.bin", DATA[: 512 * KiB]))
            await engine.download(make_task(url, filename=f"m{n}.bin"), RecordingEvents())
    finally:
        await engine.aclose()
    assert clashes == []


async def test_a_pause_after_the_last_byte_resumes_with_only_a_rename(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every byte is in, the rename hasn't happened, and the pause lands right then (Windows
    CI hit it on a slow runner). The exit checkpoint must say "complete", not keep an older
    one: the resume then just renames instead of downloading the whole file again."""
    import moltrex.backends.http.engine as engine_module

    real_stop, paused = engine_module._stop, [False]  # pyright: ignore[reportPrivateUsage]

    async def pause_here(task: asyncio.Task[None] | None) -> None:
        await real_stop(task)
        if not paused[0]:  # the first call: the bytes are in, the rename is next
            paused[0] = True
            raise asyncio.CancelledError

    monkeypatch.setattr(engine_module, "_stop", pause_here)
    url = server.url("cdn.test", server.add("late.bin", DATA))
    events = RecordingEvents()
    with pytest.raises(asyncio.CancelledError):
        await engine.download(make_task(url), events)
    last = Checkpoint.loads(events.checkpoints[-1])
    assert last is not None
    assert sum(pos - start for start, _end, pos in last.segments) == len(DATA)
    asked = len(server.requests_for("late.bin"))
    result = await engine.download(make_task(url, events.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == DATA
    assert len(server.requests_for("late.bin")) == asked  # no network: only the rename


async def test_a_normal_download_logs_no_warnings(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Warnings are for things the user (or a bug report) should notice; a download that went
    fine must not leave any, or the real ones drown."""
    url = server.url("cdn.test", server.add("calm.bin", DATA))
    with caplog.at_level(logging.WARNING, logger="moltrex"):
        await engine.download(make_task(url), RecordingEvents())
    assert [r.getMessage() for r in caplog.records] == []


async def test_a_pause_during_the_final_move_returns_the_finished_file(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The commit point (D5): once the file has its final name, a pause (or quit) arriving
    during the move doesn't undo the download. Before, the resume downloaded it all again as
    "dup (1).bin" (proven at the Phase 1 gate)."""
    import threading

    import moltrex.backends.http.engine as engine_module

    real_place, moving = engine_module.naming.place, threading.Event()

    def slow_place(part: Path, name: str, rules: object = None) -> Path:
        moving.set()
        time.sleep(0.1)  # the move is in progress when the pause lands
        return real_place(part, name, rules)  # type: ignore[arg-type]

    monkeypatch.setattr(engine_module.naming, "place", slow_place)
    url = server.url("cdn.test", server.add("dup.bin", DATA))
    running = asyncio.create_task(engine.download(make_task(url), RecordingEvents()))
    assert await asyncio.to_thread(moving.wait, 10)  # set on the disk thread
    running.cancel()  # pause...
    await asyncio.sleep(0)
    running.cancel()  # ...and quit, before the move is over
    result = await running
    assert not running.cancelled()
    assert result.path.read_bytes() == DATA
    assert sorted(p.name for p in folder.rglob("*") if p.is_file()) == ["dup.bin"]


async def test_a_pause_during_a_failing_move_stays_paused(
    engine: HttpDownloader,
    server: MisbehavingServer,
    make_task: MakeTask,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a move that *happened* is a commit: if it failed, the pause wins and the .part
    is still there to resume from."""
    import threading

    import moltrex.backends.http.engine as engine_module

    moving = threading.Event()

    def failing_place(part: Path, name: str, rules: object = None) -> Path:
        moving.set()
        time.sleep(0.1)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(engine_module.naming, "place", failing_place)
    url = server.url("cdn.test", server.add("stuck.bin", DATA))
    running = asyncio.create_task(engine.download(make_task(url), RecordingEvents()))
    assert await asyncio.to_thread(moving.wait, 10)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert [p.suffix for p in folder.iterdir()] == [".part"]


# --- servers that say "too busy" (429/503) -------------------------------------------------------


@pytest.mark.parametrize("busy", ["429", "503"])
async def test_a_connection_cap_means_fewer_connections_not_a_failure(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask, busy: str
) -> None:
    """Many mirrors allow only a few connections per client and refuse the rest. The download
    carries on with the ones that got in, instead of failing (and retrying 8 again)."""
    query = f"?max_conns=2&busy={busy}&bps=4000000"
    url = server.url("cdn.test", server.add("capped.bin", DATA) + query)
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.read_bytes() == DATA
    assert server.seen_busy["capped.bin"] > 0  # the cap really refused connections
    assert server.peak["cdn.test"] <= 2


async def test_a_busy_server_fails_with_its_retry_after(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """Refused before any connection got in: the scheduler gets the server's wait."""
    url = server.url("cdn.test", server.add("later.bin", DATA) + "?busy_first=1&retry_after=90")
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind is ErrorKind.SLOW_DOWN and info.value.retryable
    assert info.value.retry_after == 90.0


async def test_the_last_connection_refused_fails_with_a_resume_point(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """Only the probe gets in; every later request is refused. The extra connections bow out,
    then the probe's own next request is refused too. That one is the last connection, so it
    must fail the download (never leave it unfinished), keeping what it downloaded."""
    query = "?busy_after=1&retry_after=45&bps=4000000"
    url = server.url("cdn.test", server.add("closing.bin", DATA) + query)
    events = RecordingEvents()
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), events)
    assert info.value.error.kind is ErrorKind.SLOW_DOWN and info.value.retry_after == 45.0
    last = Checkpoint.loads(events.checkpoints[-1])
    assert last is not None
    assert 0 < sum(pos - start for start, _end, pos in last.segments) < len(DATA)


async def test_the_last_connection_waits_out_a_brief_refusal(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    """A capped server may still count our previous request as open for a moment. One
    connection, cut once; its reconnect is refused twice: it waits and carries on, instead of
    failing the download (which would cost one of the job's retries every time)."""
    engine.configure(settings(per_download=1))
    query = "?drop=1000000&drop_times=1&busy_nth=2,3"
    url = server.url("cdn.test", server.add("blip.bin", DATA) + query)
    result = await engine.download(make_task(url), RecordingEvents())
    assert result.path.read_bytes() == DATA
    assert server.seen_busy["blip.bin"] == 2


async def test_the_last_connection_gives_up_on_a_server_that_keeps_refusing(
    engine: HttpDownloader, server: MisbehavingServer, make_task: MakeTask
) -> None:
    query = "?busy_after=1&bps=4000000"  # no Retry-After: the reconnect limit decides
    url = server.url("cdn.test", server.add("closed.bin", DATA) + query)
    with pytest.raises(DownloadError) as info:
        await engine.download(make_task(url), RecordingEvents())
    assert info.value.error.kind is ErrorKind.SLOW_DOWN


class _FastForward:
    """A real clock whose sleeps are recorded at full length but only last a few ms."""

    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(min(seconds, 0.005))


async def test_the_last_connection_waits_as_long_as_the_server_asks(
    server: MisbehavingServer, make_task: MakeTask
) -> None:
    clock = _FastForward()
    engine = HttpDownloader(limiter=HostLimiter(16), resolver=FakeDns(), clock=clock,
                            reconnect_delay=0.01)  # fmt: skip
    engine.configure(settings(per_download=1))
    query = "?drop=1000000&drop_times=1&busy_nth=2&retry_after=7"
    url = server.url("cdn.test", server.add("ask.bin", DATA) + query)
    try:
        result = await engine.download(make_task(url), RecordingEvents())
    finally:
        await engine.aclose()
    assert result.path.read_bytes() == DATA
    assert 7.0 in clock.sleeps  # not the 0.02 s backoff


async def test_a_per_download_limit_slows_only_that_download(
    engine: HttpDownloader, server: MisbehavingServer, folder: Path
) -> None:
    """1 MiB at 512 KiB/s takes ~1.75 s (the first 0.25 s is the burst); the unlimited
    download next to it isn't held back."""
    slow = SpeedLimiter(SystemClock(), 512 * 1024)
    urls = [server.url("cdn.test", server.add(f"{n}.bin", DATA[:MiB])) for n in ("slow", "fast")]
    tasks = [
        DownloadTask("slowlimit000", urls[0], folder, None, RequestInfo(), None, speed=slow),
        DownloadTask("fastlimit000", urls[1], folder, None, RequestInfo(), None),
    ]
    loop = asyncio.get_running_loop()
    began = loop.time()
    took: dict[str, float] = {}

    async def run(task: DownloadTask) -> None:
        result = await engine.download(task, RecordingEvents())
        took[task.job_id] = loop.time() - began
        assert result.path.read_bytes() == DATA[:MiB]

    await asyncio.gather(*(run(t) for t in tasks))
    assert 1.4 <= took["slowlimit000"] <= 5.0, took
    assert took["fastlimit000"] < 1.0, took


async def test_a_broken_address_is_turned_away_before_it_is_queued(engine: HttpDownloader) -> None:
    for url in ("http://[", "http://a:99999999/", "http://:80/", "https://", "ftp://a.test/f", ""):
        assert engine.handles(url) is False, url
    for url in ("https://a.test/f", "HTTP://a.test:8080/f", "http://[::1]:80/f"):
        assert engine.handles(url) is True, url
