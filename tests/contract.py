# SPDX-License-Identifier: GPL-3.0-or-later
"""The Downloader contract (D5) as reusable checks.

Every backend must pass these: the fake one now, the real HTTP engine in Round C, and the others
later. Each check takes a backend, a task factory and the bytes the download should produce.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest

from moltrex.core.downloader import Downloader, DownloadTask
from moltrex.core.organise import DEFAULT_RULES
from tests.fakes import RecordingEvents

TaskFactory = Callable[[bytes | None], DownloadTask]  # resume_state -> task


async def check_completes(backend: Downloader, make_task: TaskFactory, expected: bytes) -> None:
    """A fresh download produces exactly the expected bytes and reports sane events."""
    events = RecordingEvents()
    result = await backend.download(make_task(None), events)
    assert result.path.read_bytes() == expected
    assert result.size == len(expected)
    assert events.metadata_calls, "backend must report metadata"
    done = [d for d, _ in events.progress_calls]
    assert done == sorted(done), "progress must never go backwards"
    assert done[-1] == len(expected)


async def check_sorts_into_its_type_folder(
    backend: Downloader, make_task: TaskFactory, expected: bytes
) -> None:
    """With organise rules, the finished file lands in its per-type subfolder (D30)."""
    task = dataclasses.replace(make_task(None), organise=DEFAULT_RULES)
    result = await backend.download(task, RecordingEvents())
    assert result.path.parent == task.dest_dir / DEFAULT_RULES.folder_for(result.path.name)
    assert result.path.read_bytes() == expected
    assert not list(task.dest_dir.rglob("*.part")), "no partial file left anywhere"


async def check_pause_and_resume(
    backend: Downloader, make_task: TaskFactory, expected: bytes, *, pause_after: int
) -> None:
    """Cancel mid-download (that is what pause is), then resume to the same bytes."""
    first = RecordingEvents()
    task = asyncio.create_task(backend.download(make_task(None), first))
    await first.reached(pause_after)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert first.checkpoints, "backend must checkpoint when cancelled"
    assert first.last_done < len(expected), "pause came too late to test resuming"

    second = RecordingEvents()
    result = await backend.download(make_task(first.checkpoints[-1]), second)
    assert result.path.read_bytes() == expected, "resumed file must be byte-identical"
    # The resumed run must pick up roughly where the first stopped. Half is the tolerance: a
    # backend may re-fetch a little data it hadn't confirmed, but never start over.
    resumed_at = second.progress_calls[0][0]
    assert resumed_at >= first.last_done // 2, (
        f"resume restarted: first run reached {first.last_done}, resumed run began at {resumed_at}"
    )


async def check_discard_removes_partial_data(
    backend: Downloader, make_task: TaskFactory, *, pause_after: int, folder: Path
) -> None:
    """After a cancel-for-good, discard() leaves nothing behind in the download folder."""
    events = RecordingEvents()
    task = asyncio.create_task(backend.download(make_task(None), events))
    await events.reached(pause_after)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert any(folder.iterdir()), "expected partial data before discard"
    await backend.discard(make_task(events.checkpoints[-1] if events.checkpoints else None))
    assert not any(folder.iterdir()), f"left behind: {list(folder.iterdir())}"
