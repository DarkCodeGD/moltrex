# SPDX-License-Identifier: GPL-3.0-or-later
"""The download queue in SQLite (D3, D20): crash-safe, private, and migrated forward.

Think of the queue file as the app's memory of what you asked it to download. These are the
promises it keeps:

* **Durable.** WAL journal + `synchronous=FULL`: a committed change survives an app crash *and*
  a power cut (D20). Golden rule 3: never lose a download.
* **Private.** The file is created 0600 in a 0700 folder. Queued URLs can carry signed tokens,
  and SQLite gives its -wal/-shm side files the same permissions as the database.
* **Cookies go with their job (D56).** A download's browser cookies sit in their own table,
  never in the job's row (which is copied and shown). The database itself drops them: a foreign
  key cascades a job's deletion to its cookies, and a trigger deletes them when the job turns
  "done", both inside the transaction of that very write.
* **Versioned.** `PRAGMA user_version` records the schema version. Each migration runs in its
  own transaction, so an upgrade is all-or-nothing. A database from a *newer* Moltrex raises
  StoreTooNewError and is never modified.
* **Self-healing on corruption.** An unreadable file is moved aside to `queue.db.broken-<time>`
  (with its -wal/-shm), and a fresh empty queue starts. Losing the queue is bad; refusing to
  start at all is worse, and the broken copy stays available for rescue.

One connection is guarded by a lock. CoreAPI calls it from a single worker thread; the lock just
makes misuse from another thread safe instead of corrupting.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from moltrex.core.failures import ErrorKind
from moltrex.core.job import BrowserCookie, Job, JobError, JobState, RequestInfo
from moltrex.core.store import StoreTooNewError, StoreUnavailableError

QUEUE_FILE_NAME = "queue.db"

# Append-only. Never edit a released migration: add a new one instead.
MIGRATIONS: tuple[str, ...] = (
    # 1: the jobs table
    """
    CREATE TABLE jobs (
        id            TEXT PRIMARY KEY,
        position      INTEGER NOT NULL,
        url           TEXT NOT NULL,
        backend       TEXT NOT NULL,
        state         TEXT NOT NULL,
        filename      TEXT,
        target_dir    TEXT,
        size_total    INTEGER,
        size_done     INTEGER NOT NULL DEFAULT 0,
        created_at    REAL NOT NULL,
        updated_at    REAL NOT NULL,
        request_json  TEXT NOT NULL DEFAULT '{}',
        error_json    TEXT,
        backend_state BLOB
    );
    CREATE INDEX jobs_by_position ON jobs (position, created_at);
    """,
    # 2: auto-organise (D30). Jobs from before it keep their folder as it is.
    """
    ALTER TABLE jobs ADD COLUMN organise INTEGER NOT NULL DEFAULT 0;
    """,
    # 3: per-download speed limits (D39), in KiB/s; 0 = none.
    """
    ALTER TABLE jobs ADD COLUMN speed_limit INTEGER NOT NULL DEFAULT 0;
    """,
    # 4: the browser's cookies for a download, until it ends (D56).
    """
    CREATE TABLE cookies (
        job_id    TEXT NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
        name      TEXT NOT NULL,
        value     TEXT NOT NULL,
        domain    TEXT NOT NULL,
        path      TEXT NOT NULL DEFAULT '/',
        secure    INTEGER NOT NULL DEFAULT 0,
        host_only INTEGER NOT NULL DEFAULT 1,
        expires   REAL
    );
    CREATE INDEX cookies_by_job ON cookies (job_id);
    CREATE TRIGGER cookies_go_when_done AFTER UPDATE OF state ON jobs
        WHEN NEW.state = 'done'
    BEGIN
        DELETE FROM cookies WHERE job_id = NEW.id;
    END;
    """,
)
SCHEMA_VERSION = len(MIGRATIONS)

_COLUMN_NAMES = (
    "id", "position", "url", "backend", "state", "filename", "target_dir", "size_total",
    "size_done", "created_at", "updated_at", "request_json", "error_json", "backend_state",
    "organise", "speed_limit",
)  # fmt: skip
_COLUMNS = ", ".join(_COLUMN_NAMES)

# Every statement is built once, here, from the fixed column names above (never from input), so
# none of them is an injection vector. All values go through "?" placeholders.
_INSERT_SQL = f"INSERT INTO jobs ({_COLUMNS}) VALUES ({', '.join('?' * len(_COLUMN_NAMES))})"  # noqa: S608
_UPDATE_SQL = (
    "UPDATE jobs SET " + ", ".join(f"{c} = ?" for c in _COLUMN_NAMES[1:]) + " WHERE id = ?"  # noqa: S608
)
_SELECT_ONE_SQL = f"SELECT {_COLUMNS} FROM jobs WHERE id = ?"  # noqa: S608
_SELECT_ALL_SQL = f"SELECT {_COLUMNS} FROM jobs ORDER BY position, created_at"  # noqa: S608
_INSERT_COOKIE_SQL = (
    "INSERT INTO cookies (job_id, name, value, domain, path, secure, host_only, expires) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
)
_SELECT_COOKIES_SQL = (
    "SELECT job_id, name, value, domain, path, secure, host_only, expires FROM cookies "
    "ORDER BY job_id, rowid"
)


class SqliteJobStore:
    """`JobStore` backed by one SQLite file."""

    def __init__(self, conn: sqlite3.Connection, path: Path) -> None:
        self._conn = conn
        self._lock = threading.Lock()
        self.path = path

    # --- opening -------------------------------------------------------------------------------

    @classmethod
    def open(cls, path: Path) -> tuple[SqliteJobStore, list[str]]:
        """Open (or create) the queue at `path`. Returns the store and plain-language problems.

        Only real corruption moves the file aside. "Locked", "disk I/O error" or "unable to
        open" describe the moment, not the file (another Moltrex, a crashed process whose
        locks Windows hasn't let go of yet, a permissions slip): those are retried briefly,
        then refused with StoreUnavailableError, and the queue is never touched."""
        for delay in (*OPEN_RETRY_DELAYS, None):
            try:
                return cls(_connect(path), path), []
            except sqlite3.DatabaseError as exc:
                if _is_corruption(exc):
                    moved = _quarantine(path)
                    problem = (
                        f"the download queue couldn't be read ({exc}); "
                        f"moved it to {moved.name} and started with an empty queue"
                    )
                    return cls(_connect(path), path), [problem]
                if delay is None:
                    raise StoreUnavailableError(
                        f"the download queue ({path.name}) can't be opened right now ({exc}). "
                        "Is Moltrex already running? The queue was left untouched."
                    ) from exc
                time.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover - the loop always returns

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- JobStore ------------------------------------------------------------------------------

    def add(self, job: Job, cookies: Sequence[BrowserCookie] = ()) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                try:
                    self._conn.execute(_INSERT_SQL, _to_row(job))
                except sqlite3.IntegrityError as exc:
                    raise KeyError(f"job {job.id} already exists") from exc
                self._conn.executemany(
                    _INSERT_COOKIE_SQL, [(job.id, *_cookie_row(c)) for c in cookies]
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def relink(self, job: Job, cookies: Sequence[BrowserCookie]) -> None:
        row = _to_row(job)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self._conn.execute(_UPDATE_SQL, (*row[1:], row[0])).rowcount == 0:
                    raise KeyError(f"job {job.id} doesn't exist")
                self._conn.execute("DELETE FROM cookies WHERE job_id = ?", (job.id,))
                self._conn.executemany(
                    _INSERT_COOKIE_SQL, [(job.id, *_cookie_row(c)) for c in cookies]
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def saved_cookies(self) -> dict[str, tuple[BrowserCookie, ...]]:
        with self._lock:
            rows = self._conn.execute(_SELECT_COOKIES_SQL).fetchall()
        out: dict[str, list[BrowserCookie]] = {}
        for job_id, *cookie in rows:
            out.setdefault(job_id, []).append(_cookie_from_row(cookie))
        return {job_id: tuple(cookies) for job_id, cookies in out.items()}

    def update(self, job: Job) -> None:
        row = _to_row(job)
        with self._lock:
            cur = self._conn.execute(_UPDATE_SQL, (*row[1:], row[0]))
        if cur.rowcount == 0:
            raise KeyError(f"job {job.id} doesn't exist")

    def update_many(self, jobs: Sequence[Job]) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for job in jobs:
                    row = _to_row(job)
                    if self._conn.execute(_UPDATE_SQL, (*row[1:], row[0])).rowcount == 0:
                        raise KeyError(f"job {job.id} doesn't exist")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute(_SELECT_ONE_SQL, (job_id,)).fetchone()
        return _from_row(row) if row else None

    def list_jobs(self) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(_SELECT_ALL_SQL).fetchall()
        return [_from_row(r) for r in rows]

    def delete(self, job_id: str) -> bool:
        with self._lock:
            return self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount > 0

    def delete_many(self, job_ids: Sequence[str]) -> int:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                gone = sum(
                    self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount
                    for job_id in job_ids
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return gone

    def next_position(self) -> int:
        with self._lock:
            (highest,) = self._conn.execute("SELECT MAX(position) FROM jobs").fetchone()
        return 0 if highest is None else highest + 1


# --- connection + migrations ----------------------------------------------------------------------


# Seconds to wait between attempts to open a queue that's locked or briefly unreadable.
OPEN_RETRY_DELAYS = (0.1, 0.25, 0.5, 1.0)
_CORRUPTION_CODES = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


class _CorruptError(sqlite3.DatabaseError):
    """Our own integrity check failed."""


def _is_corruption(exc: sqlite3.DatabaseError) -> bool:
    """Is the FILE damaged (move it aside), rather than the moment bad (retry, then refuse)?"""
    if isinstance(exc, _CorruptError):
        return True
    code = getattr(exc, "sqlite_errorcode", None)
    return code is not None and (code & 0xFF) in _CORRUPTION_CODES  # extended -> primary code


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    if not path.exists():  # create it 0600 before SQLite does, so it's never world-readable
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))

    # isolation_level=None: autocommit, and we open transactions explicitly where needed.
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        (ok,) = conn.execute("PRAGMA quick_check").fetchone()
        if ok != "ok":
            raise _CorruptError(f"integrity check failed: {ok}")
        _migrate(conn, path)
    except BaseException:
        conn.close()
        raise
    return conn


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    if version > SCHEMA_VERSION:
        raise StoreTooNewError(
            f"{path.name} was created by a newer Moltrex (queue version {version}, this one "
            f"understands up to {SCHEMA_VERSION}). Update Moltrex to open it; "
            "it was left untouched."
        )
    for number in range(version + 1, SCHEMA_VERSION + 1):
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _statements(MIGRATIONS[number - 1]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {number}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def _statements(script: str) -> list[str]:
    """Split a migration into statements. (`executescript` would COMMIT on its own, breaking the
    one-transaction-per-migration guarantee.) A trigger's body has ';' inside it, so a piece
    only ends a statement once SQLite agrees it's a complete one."""
    out: list[str] = []
    pending = ""
    for piece in script.split(";"):
        pending += piece + ";"
        if sqlite3.complete_statement(pending):
            if pending.strip(" \n;"):
                out.append(pending.strip())
            pending = ""
    if pending.strip(" \n;"):
        raise ValueError(f"an unfinished statement in a migration: {pending.strip()[:60]}")
    return out


def _quarantine(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.broken-{stamp}")
    n = 1
    while target.exists():
        n += 1
        target = path.with_name(f"{path.name}.broken-{stamp}-{n}")
    for suffix in ("", "-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            side.replace(target.with_name(target.name + suffix))
    return target


# --- row mapping ----------------------------------------------------------------------------------


def _to_row(job: Job) -> tuple[Any, ...]:
    request = {
        "referrer": job.request.referrer,
        "user_agent": job.request.user_agent,
        "headers": [list(h) for h in job.request.headers],
        "page": job.request.page,
        "private": job.request.private,
    }
    error = (
        None
        if job.error is None
        else json.dumps(
            # the message isn't stored: it comes from the ErrorKind table, in today's wording
            {"kind": job.error.kind.value, "detail": job.error.detail}
        )
    )
    return (
        job.id,
        job.position,
        job.url,
        job.backend,
        job.state.value,
        job.filename,
        job.target_dir,
        job.size_total,
        job.size_done,
        job.created_at,
        job.updated_at,
        json.dumps(request),
        error,
        job.backend_state,
        int(job.organise),
        job.speed_limit,
    )


def _cookie_row(cookie: BrowserCookie) -> tuple[Any, ...]:
    return (
        cookie.name,
        cookie.value,
        cookie.domain,
        cookie.path,
        int(cookie.secure),
        int(cookie.host_only),
        cookie.expires,
    )


def _cookie_from_row(row: Sequence[Any]) -> BrowserCookie:
    name, value, domain, path, secure, host_only, expires = row
    return BrowserCookie(
        name, value, domain, path, secure=bool(secure), host_only=bool(host_only), expires=expires
    )


def _from_row(row: tuple[Any, ...]) -> Job:
    (id_, position, url, backend, state, filename, target_dir, size_total, size_done,
     created_at, updated_at, request_json, error_json, backend_state, organise,
     speed_limit) = row  # fmt: skip
    req = json.loads(request_json)
    err = json.loads(error_json) if error_json else None
    return Job(
        id=id_,
        url=url,
        created_at=created_at,
        updated_at=updated_at,
        backend=backend,
        state=JobState(state),
        position=position,
        filename=filename,
        target_dir=target_dir,
        size_total=size_total,
        size_done=size_done,
        request=RequestInfo(
            referrer=req.get("referrer"),
            user_agent=req.get("user_agent"),
            headers=tuple((k, v) for k, v in req.get("headers", [])),
            page=req.get("page"),  # missing in a queue from before D73
            private=bool(req.get("private", False)),
        ),
        error=JobError(ErrorKind(err["kind"]), err.get("detail", "")) if err else None,
        backend_state=backend_state,
        organise=bool(organise),
        speed_limit=speed_limit,
    )
