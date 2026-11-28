# SPDX-License-Identifier: GPL-3.0-or-later
"""The D5 contract, proven on the fake backend (the HTTP engine reuses tests/contract.py)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from moltrex.core.downloader import (
    Downloader,
    DownloadError,
    DownloadEvents,
    DownloadTask,
    keep_finished_result,
)
from moltrex.core.job import RequestInfo
from tests import contract
from tests.fakes import FakeDownloader, RecordingEvents

PAYLOAD = bytes(range(256)) * 64  # 16 KiB of non-repeating-per-chunk data


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    d = tmp_path / "dl"
    d.mkdir()
    return d


@pytest.fixture
def make_task(folder: Path) -> contract.TaskFactory:
    def factory(resume_state: bytes | None) -> DownloadTask:
        return DownloadTask(
            job_id="j1",
            url="fake://host/file.bin",
            dest_dir=folder,
            filename="file.bin",
            request=RequestInfo(),
            resume_state=resume_state,
        )

    return factory


def test_fakes_satisfy_the_protocols() -> None:
    backend: Downloader = FakeDownloader(PAYLOAD)  # pyright checks these structurally
    events: DownloadEvents = RecordingEvents()
    assert backend.handles("fake://x") and not backend.handles("https://x")
    assert events is not None


async def test_completes(make_task: contract.TaskFactory) -> None:
    await contract.check_completes(FakeDownloader(PAYLOAD), make_task, PAYLOAD)


async def test_sorts_into_its_type_folder(make_task: contract.TaskFactory) -> None:
    await contract.check_sorts_into_its_type_folder(FakeDownloader(PAYLOAD), make_task, PAYLOAD)


async def test_pause_and_resume_continues_instead_of_restarting(
    make_task: contract.TaskFactory,
) -> None:
    backend = FakeDownloader(PAYLOAD, chunk=512)
    await contract.check_pause_and_resume(backend, make_task, PAYLOAD, pause_after=4096)
    # Resume continued from the checkpoint: barely more than the payload crossed the "network".
    assert backend.runs == 2
    assert backend.bytes_served < len(PAYLOAD) + 2 * 512


async def test_discard(make_task: contract.TaskFactory, folder: Path) -> None:
    await contract.check_discard_removes_partial_data(
        FakeDownloader(PAYLOAD, chunk=512), make_task, pause_after=2048, folder=folder
    )


async def test_failure_is_a_plain_retryable_error_with_a_checkpoint(
    make_task: contract.TaskFactory,
) -> None:
    backend = FakeDownloader(PAYLOAD, chunk=1024, fail_at=8192)
    events = RecordingEvents()
    with pytest.raises(DownloadError) as err:
        await backend.download(make_task(None), events)
    assert err.value.retryable and err.value.error.message == "The connection dropped."
    # The checkpoint written on failure lets a retry pick up where it broke.
    result = await backend.download(make_task(events.checkpoints[-1]), RecordingEvents())
    assert result.path.read_bytes() == PAYLOAD


async def test_cancel_before_any_progress_is_clean(
    make_task: contract.TaskFactory, folder: Path
) -> None:
    backend = FakeDownloader(PAYLOAD)
    task = asyncio.create_task(backend.download(make_task(None), RecordingEvents()))
    task.cancel()  # cancelled before it ever ran
    with pytest.raises(asyncio.CancelledError):
        await task
    await backend.discard(make_task(None))
    assert not any(folder.iterdir())


async def test_keep_finished_result_undoes_every_pending_cancel() -> None:
    """A job can be paused and then shut down: two cancels. Absorbing only one would leave
    asyncio thinking the task is still being cancelled."""
    reached = asyncio.Event()

    async def finishing_anyway() -> str:
        try:
            reached.set()
            await asyncio.Event().wait()  # "the move is in progress"
        except asyncio.CancelledError:
            pass
        current = asyncio.current_task()
        assert current is not None
        pending = current.cancelling()
        keep_finished_result()
        return f"done ({pending} cancels absorbed, {current.cancelling()} left)"

    task = asyncio.create_task(finishing_anyway())
    await reached.wait()
    task.cancel()
    task.cancel()
    assert await task == "done (2 cancels absorbed, 0 left)"
    assert not task.cancelled()
