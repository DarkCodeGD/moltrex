# SPDX-License-Identifier: GPL-3.0-or-later
"""The SQLite queue: lossless, ordered, durable, private, migrated, and calm about corruption."""

from __future__ import annotations

import dataclasses
import sqlite3
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from moltrex.core.job import Job, JobError, JobState, RequestInfo
from moltrex.core.store import JobStore, StoreTooNewError
from moltrex.store.sqlite import MIGRATIONS, SCHEMA_VERSION, SqliteJobStore

NOW = 1_700_000_000.0


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "queue.db"


@pytest.fixture
def store(db_path: Path) -> Iterator[SqliteJobStore]:
    s, problems = SqliteJobStore.open(db_path)
    assert problems == []
    yield s
    s.close()


def make_job(**changes: object) -> Job:
    return dataclasses.replace(Job.create("https://example.com/big.iso", now=NOW), **changes)  # type: ignore[arg-type]


def test_store_satisfies_the_core_protocol(store: SqliteJobStore) -> None:
    as_protocol: JobStore = store  # pyright checks this structurally
    assert as_protocol.list_jobs() == []


def test_every_field_round_trips(store: SqliteJobStore) -> None:
    job = make_job(
        backend="http",
        state=JobState.FAILED,
        position=7,
        filename="big.iso",
        target_dir="/home/u/Downloads/Disk images",
        size_total=5_700_000_000,  # > 2^32: must not truncate
        size_done=123,
        request=RequestInfo(
            referrer="https://example.com/",
            user_agent="Mozilla/5.0",
            headers=(("Accept", "*/*"), ("Accept-Language", "en")),
        ),
        error=JobError("http_403", "This link needs you to be signed in.", "HTTP 403"),
        backend_state=b"\x00\x01binary\xff",
    )
    store.add(job)
    assert store.get(job.id) == job


def test_none_fields_round_trip(store: SqliteJobStore) -> None:
    job = make_job()  # filename, target_dir, size_total, error, backend_state all None
    store.add(job)
    assert store.get(job.id) == job


def test_queue_order_is_position_then_age(store: SqliteJobStore) -> None:
    late = make_job(position=1, created_at=NOW + 10)
    early = make_job(position=1, created_at=NOW)
    first = make_job(position=0, created_at=NOW + 99)
    for j in (late, early, first):
        store.add(j)
    assert [j.id for j in store.list_jobs()] == [first.id, early.id, late.id]


def test_next_position_appends(store: SqliteJobStore) -> None:
    assert store.next_position() == 0
    store.add(make_job(position=0))
    store.add(make_job(position=5))
    assert store.next_position() == 6


def test_update_and_delete(store: SqliteJobStore) -> None:
    job = make_job()
    store.add(job)
    running = job.transition(JobState.RUNNING, now=NOW + 1).with_progress(50, 100, now=NOW + 2)
    store.update(running)
    assert store.get(job.id) == running
    assert store.delete(job.id) is True
    assert store.get(job.id) is None
    assert store.delete(job.id) is False


def test_duplicate_add_and_missing_update_raise(store: SqliteJobStore) -> None:
    job = make_job()
    store.add(job)
    with pytest.raises(KeyError):
        store.add(job)
    with pytest.raises(KeyError):
        store.update(make_job())


def test_queue_survives_reopening(db_path: Path) -> None:
    store, _ = SqliteJobStore.open(db_path)
    job = make_job(filename="keep.iso")
    store.add(job)
    store.close()
    reopened, problems = SqliteJobStore.open(db_path)
    assert problems == [] and reopened.list_jobs() == [job]
    reopened.close()


def test_durability_pragmas(store: SqliteJobStore, db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)  # persisted in the file
    finally:
        conn.close()
    assert store._conn.execute("PRAGMA synchronous").fetchone() == (2,)  # 2 = FULL (D20)
    assert store._conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_migrations_are_numbered_by_position() -> None:
    assert SCHEMA_VERSION == len(MIGRATIONS) >= 1


def test_database_from_a_newer_moltrex_is_refused_and_untouched(db_path: Path) -> None:
    store, _ = SqliteJobStore.open(db_path)
    store.add(make_job())
    store._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 5}")
    store.close()
    before = db_path.read_bytes()
    with pytest.raises(StoreTooNewError, match="newer Moltrex"):
        SqliteJobStore.open(db_path)
    assert db_path.read_bytes() == before
    assert not list(db_path.parent.glob("*.broken-*"))  # not mistaken for corruption


def test_corrupted_file_is_moved_aside_and_a_fresh_queue_starts(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_bytes(b"this is not a database at all" * 100)
    store, problems = SqliteJobStore.open(db_path)
    try:
        assert len(problems) == 1 and "couldn't be read" in problems[0]
        assert store.list_jobs() == []
        broken = list(db_path.parent.glob("queue.db.broken-*"))
        assert len(broken) == 1 and broken[0].read_bytes().startswith(b"this is not a database")
        store.add(make_job())  # the fresh queue works
    finally:
        store.close()


@pytest.mark.linux
def test_queue_files_are_private(store: SqliteJobStore, db_path: Path) -> None:
    store.add(make_job())  # make sure -wal/-shm exist
    assert stat.S_IMODE(db_path.parent.stat().st_mode) == 0o700
    for f in db_path.parent.iterdir():
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f.name


def test_concurrent_writers_from_threads(store: SqliteJobStore) -> None:
    errors: list[BaseException] = []

    def writer(n: int) -> None:
        try:
            for i in range(25):
                store.add(make_job(position=n * 100 + i))
        except BaseException as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(store.list_jobs()) == 100


def test_update_many_is_all_or_nothing(store: SqliteJobStore) -> None:
    a, b = make_job(position=0), make_job(position=1)
    store.add(a)
    store.add(b)
    store.update_many([dataclasses.replace(a, position=1), dataclasses.replace(b, position=0)])
    assert [j.id for j in store.list_jobs()] == [b.id, a.id]
    ghost = make_job()
    with pytest.raises(KeyError):
        store.update_many([dataclasses.replace(a, position=9), ghost])
    assert store.get(a.id) == dataclasses.replace(a, position=1)  # rolled back
