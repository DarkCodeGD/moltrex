# SPDX-License-Identifier: GPL-3.0-or-later
"""The SQLite queue: lossless, ordered, durable, private, migrated, and calm about corruption."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, Job, JobError, JobState, RequestInfo
from moltrex.core.store import JobStore, StoreTooNewError, StoreUnavailableError
from moltrex.store import sqlite as sqlite_module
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
            page="https://example.com/downloads?tab=iso",
            private=True,
        ),
        error=JobError(ErrorKind.NEEDS_SIGN_IN, "HTTP 403 Forbidden"),
        backend_state=b"\x00\x01binary\xff",
        organise=True,
        speed_limit=512,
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


def test_delete_many_in_one_go(store: SqliteJobStore, db_path: Path) -> None:
    jobs = [make_job(url=f"https://h/{n}") for n in range(4)]
    for job in jobs:
        store.add(job)
    assert store.delete_many([jobs[0].id, jobs[2].id, "ghost"]) == 2
    assert [j.id for j in store.list_jobs()] == [jobs[1].id, jobs[3].id]
    assert store.delete_many([]) == 0
    reopened, _ = SqliteJobStore.open(db_path)  # a second connection sees it: committed
    try:
        assert [j.id for j in reopened.list_jobs()] == [jobs[1].id, jobs[3].id]
    finally:
        reopened.close()


class _BreaksHalfway(list[str]):
    """Ids that fail after the first one, like a disk error in the middle of the deletes."""

    def __iter__(self) -> Iterator[str]:
        yield self[0]
        raise OSError("disk went away")


def test_delete_many_is_all_or_nothing(store: SqliteJobStore) -> None:
    jobs = [make_job(url=f"https://h/{n}") for n in range(2)]
    for job in jobs:
        store.add(job)
    with pytest.raises(OSError, match="disk went away"):
        store.delete_many(_BreaksHalfway([jobs[0].id, jobs[1].id]))
    assert len(store.list_jobs()) == 2  # the first delete was rolled back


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


# --- a bad moment is not a bad file -------------------------------------------------------------


def _queue_with_one_job(db_path: Path) -> bytes:
    store, _ = SqliteJobStore.open(db_path)
    store.add(make_job())
    store.close()
    return db_path.read_bytes()


@pytest.fixture
def fast_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sqlite_module, "OPEN_RETRY_DELAYS", (0.001, 0.001, 0.001))


def test_a_briefly_unreadable_queue_is_retried_not_quarantined(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, fast_retries: None
) -> None:
    """E.g. Moltrex restarting right after a crash, while Windows still holds the dead
    process's locks: "disk I/O error" for a moment, then fine."""
    _queue_with_one_job(db_path)
    real_connect, failures = sqlite_module._connect, [2]  # pyright: ignore[reportPrivateUsage]

    def flaky(path: Path) -> sqlite3.Connection:
        if failures[0]:
            failures[0] -= 1
            raise sqlite3.OperationalError("disk I/O error")
        return real_connect(path)

    monkeypatch.setattr(sqlite_module, "_connect", flaky)
    store, problems = SqliteJobStore.open(db_path)
    try:
        assert problems == [] and len(store.list_jobs()) == 1
    finally:
        store.close()
    assert not list(db_path.parent.glob("*.broken-*"))


def test_a_queue_that_stays_locked_is_refused_and_left_untouched(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, fast_retries: None
) -> None:
    before = _queue_with_one_job(db_path)

    def locked(path: Path) -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite_module, "_connect", locked)
    with pytest.raises(StoreUnavailableError, match="left untouched"):
        SqliteJobStore.open(db_path)
    assert db_path.read_bytes() == before and not list(db_path.parent.glob("*.broken-*"))


@pytest.mark.linux
def test_a_queue_we_may_not_read_is_refused_not_replaced(db_path: Path, fast_retries: None) -> None:
    before = _queue_with_one_job(db_path)
    db_path.chmod(0o000)
    try:
        with pytest.raises(StoreUnavailableError):
            SqliteJobStore.open(db_path)
    finally:
        db_path.chmod(0o600)
    assert db_path.read_bytes() == before and not list(db_path.parent.glob("*.broken-*"))


def test_damaged_pages_count_as_corruption(db_path: Path) -> None:
    """A valid header with garbage inside fails the integrity check: that one IS moved aside."""
    data = bytearray(_queue_with_one_job(db_path))
    for wal in db_path.parent.glob("queue.db-*"):
        wal.unlink()
    data[4096:8192] = b"\xff" * 4096  # scribble over page 2 (the jobs table) entirely
    db_path.write_bytes(bytes(data))
    store, problems = SqliteJobStore.open(db_path)
    store.close()
    assert len(problems) == 1 and list(db_path.parent.glob("queue.db.broken-*"))


@pytest.mark.parametrize(
    ("code", "corrupt"),
    [(11, True), (779, True), (26, True), (5, False), (10, False), (5130, False), (14, False)],
)  # CORRUPT, CORRUPT_INDEX (extended), NOTADB | BUSY, IOERR, IOERR_SHMLOCK, CANTOPEN
def test_only_corruption_codes_count_as_a_damaged_file(code: int, corrupt: bool) -> None:
    exc = sqlite3.DatabaseError("x")
    exc.sqlite_errorcode = code
    assert sqlite_module._is_corruption(exc) is corrupt  # pyright: ignore[reportPrivateUsage]


def test_a_version_1_queue_is_migrated_and_its_jobs_keep_their_folder(db_path: Path) -> None:
    """Schema 2 added `organise` (D30). Jobs from before it were never promised sorting."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(MIGRATIONS[0])
    conn.execute(
        "INSERT INTO jobs (id, position, url, backend, state, target_dir, created_at, updated_at)"
        " VALUES ('old1', 0, 'https://x.test/a.iso', 'http', 'paused', '/dl', 1.0, 1.0)"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    store, problems = SqliteJobStore.open(db_path)
    try:
        assert problems == []
        old = store.get("old1")
        assert old is not None and old.target_dir == "/dl" and old.organise is False
        assert old.speed_limit == 0  # schema 3 (D39): no limit of its own
        assert store._conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)  # pyright: ignore[reportPrivateUsage]
    finally:
        store.close()


def test_an_error_stored_in_the_old_format_still_loads(store: SqliteJobStore) -> None:
    """Before the taxonomy (D12) rows carried their own message and free-form kinds."""
    store.add(make_job(state=JobState.FAILED, error=JobError(ErrorKind.NETWORK, "x")))
    job_id = store.list_jobs()[0].id
    old = json.dumps(
        {
            "kind": "http_400",
            "message": "The server refused the download (error 400).",
            "detail": "HTTP 400 Bad Request",
        }
    )
    store._conn.execute("UPDATE jobs SET error_json = ? WHERE id = ?", (old, job_id))  # pyright: ignore[reportPrivateUsage]
    loaded = store.get(job_id)
    assert loaded is not None and loaded.error is not None
    assert loaded.error == JobError(ErrorKind.HTTP_OTHER, "HTTP 400 Bad Request")
    assert loaded.error.message == "The server refused the download."  # today's wording


# --- a download's browser cookies (D56) ---------------------------------------------------------

SID = BrowserCookie(
    "sid", "secret-session-value", "lumen-linux.example", "/", secure=True, expires=1.8e9
)
DOMAIN = BrowserCookie("lang", "en", ".lumen-linux.example", "/get", host_only=False)


def test_cookies_are_saved_with_their_job_and_only_in_their_own_table(
    store: SqliteJobStore, db_path: Path
) -> None:
    job = make_job()
    store.add(job, [SID, DOMAIN])
    store.add(make_job())  # one without any
    store.close()
    reopened, _ = SqliteJobStore.open(db_path)
    try:
        assert reopened.saved_cookies() == {job.id: (SID, DOMAIN)}  # every field, in order
        row = reopened._conn.execute("SELECT * FROM jobs WHERE id = ?", (job.id,)).fetchone()  # pyright: ignore[reportPrivateUsage]
        assert "secret-session-value" not in repr(row)  # never in the row that's copied and shown
    finally:
        reopened.close()


@pytest.mark.parametrize("many", [False, True])
def test_a_job_turning_done_takes_its_cookies_with_it_in_the_same_write(
    store: SqliteJobStore, many: bool
) -> None:
    job, other = make_job(), make_job()
    store.add(job, [SID])
    store.add(other, [DOMAIN])
    running = job.transition(JobState.RUNNING, now=NOW)
    store.update(running)
    failed = running.transition(JobState.FAILED, now=NOW, error=JobError(ErrorKind.NETWORK))
    store.update(failed)
    assert store.saved_cookies() == {job.id: (SID,), other.id: (DOMAIN,)}  # a retry needs them
    done = failed.transition(JobState.QUEUED, now=NOW).transition(JobState.RUNNING, now=NOW)
    done = done.transition(JobState.DONE, now=NOW)
    if many:
        store.update_many([done])
    else:
        store.update(done)
    assert store.saved_cookies() == {other.id: (DOMAIN,)}


def test_a_new_link_replaces_the_job_and_its_cookies_in_one_write(store: SqliteJobStore) -> None:
    job, other = make_job(), make_job()
    store.add(job, [SID])
    store.add(other, [SID])
    fresh = dataclasses.replace(job, url="https://lumen-linux.example/get?signed=new")
    store.relink(fresh, [DOMAIN])
    assert store.get(job.id) == fresh
    assert store.saved_cookies() == {job.id: (DOMAIN,), other.id: (SID,)}


def test_a_new_link_is_all_or_nothing(store: SqliteJobStore) -> None:
    job = make_job()
    store.add(job, [SID])
    broken = dataclasses.replace(DOMAIN, name=None)  # type: ignore[arg-type] - breaks the table's NOT NULL
    with pytest.raises(sqlite3.IntegrityError):
        store.relink(
            dataclasses.replace(job, url="https://lumen-linux.example/new"), [DOMAIN, broken]
        )
    assert store.get(job.id) == job  # the old link, still with its own cookies
    assert store.saved_cookies() == {job.id: (SID,)}
    with pytest.raises(KeyError):
        store.relink(make_job(), [SID])  # one that isn't in the queue
    assert store.saved_cookies() == {job.id: (SID,)}


def test_a_queue_from_before_pages_were_kept_still_loads(store: SqliteJobStore) -> None:
    job = make_job()
    store.add(job)
    store._conn.execute('UPDATE jobs SET request_json = \'{"referrer": "https://a.example/"}\'')  # pyright: ignore[reportPrivateUsage]
    loaded = store.get(job.id)
    assert loaded is not None
    assert loaded.request == RequestInfo(referrer="https://a.example/")


def test_removed_jobs_take_their_cookies_with_them(store: SqliteJobStore) -> None:
    jobs = [make_job() for _ in range(3)]
    for job in jobs:
        store.add(job, [SID])
    store.delete(jobs[0].id)
    store.delete_many([jobs[1].id])
    assert store.saved_cookies() == {jobs[2].id: (SID,)}


def test_a_refused_add_saves_no_cookies(store: SqliteJobStore) -> None:
    job = make_job()
    store.add(job)
    with pytest.raises(KeyError):
        store.add(job, [SID])
    assert store.saved_cookies() == {}


def test_a_version_3_queue_gains_the_cookie_table_and_keeps_its_jobs(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    for script in MIGRATIONS[:3]:
        conn.executescript(script)
    conn.execute(
        "INSERT INTO jobs (id, position, url, backend, state, created_at, updated_at)"
        " VALUES ('old1', 0, 'https://x.test/a.iso', 'http', 'paused', 1.0, 1.0)"
    )
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()
    store, problems = SqliteJobStore.open(db_path)
    try:
        assert problems == [] and store.get("old1") is not None
        assert store.saved_cookies() == {}
        store.add(make_job(id="new1"), [SID])
        assert store.saved_cookies() == {"new1": (SID,)}
    finally:
        store.close()


def test_migrations_split_into_whole_statements_triggers_included() -> None:
    script = "CREATE TABLE a (x);\nCREATE TRIGGER t AFTER INSERT ON a BEGIN DELETE FROM a; END;\n"
    assert sqlite_module._statements(script) == [  # pyright: ignore[reportPrivateUsage]
        "CREATE TABLE a (x);",
        "CREATE TRIGGER t AFTER INSERT ON a BEGIN DELETE FROM a; END;",
    ]
    with pytest.raises(ValueError, match="unfinished"):
        sqlite_module._statements("CREATE TRIGGER t AFTER INSERT ON a BEGIN DELETE FROM a;")  # pyright: ignore[reportPrivateUsage]
