# SPDX-License-Identifier: GPL-3.0-or-later
"""The download list as Qt models (D40): Python owns the state, QML only draws it.

`JobListModel` mirrors the core's queue from its events. Each row remembers the number (`seq`)
of the newest event it has seen, so a progress batch that was gathered *before* a state change
can't drag the row back: if the core said "paused at 1.2 GB" (event 41), a progress update for
1.1 GB (event 39) that arrives later is ignored.

Until the first snapshot (`load`) arrives, events are kept and replayed afterwards, minus the
ones the snapshot already includes. Nothing is lost in the gap between subscribing and loading.

`JobFilter` is what the window shows: a state group and a category from the sidebar, plus a
search, or a single job (the inspector shows its one row through its own filter, so it never
duplicates a role).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, ClassVar

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import (
    QAbstractListModel,
    QByteArray,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QUrl,
    Signal,
    Slot,
)

from moltrex.browser.pages import has_page
from moltrex.core.events import (
    CoreEvent,
    JobAdded,
    JobChanged,
    JobProgress,
    JobRemoved,
    JobRetrying,
    QueueReordered,
)
from moltrex.core.failures import Fix
from moltrex.core.job import ACTIVE_STATES, Job, JobState
from moltrex.core.organise import DEFAULT_RULES, OrganiseRules
from moltrex.ui import format as fmt
from moltrex.ui.words import say, translate

Index = QModelIndex | QPersistentModelIndex


class StateKey(enum.StrEnum):
    """The five looks a download can have (docs/DESIGN.md, "Download states")."""

    ACTIVE = "active"
    QUEUED = "queued"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"


STATE_KEY: dict[JobState, StateKey] = {
    JobState.RUNNING: StateKey.ACTIVE,
    JobState.VERIFYING: StateKey.ACTIVE,
    JobState.QUEUED: StateKey.QUEUED,
    JobState.PAUSED: StateKey.PAUSED,
    JobState.DONE: StateKey.DONE,
    JobState.FAILED: StateKey.FAILED,
}


class LinkWait(enum.Enum):
    """A failed download the user is getting a new link for (D73), and how its page opened."""

    EXTENSION = enum.auto()  # by Moltrex's extension: it's sure to see the next click
    BROWSER = enum.auto()  # by the desktop's browser, where the extension may not be
    PRIVATE = enum.auto()  # not at all: it came from a private window


def _link_wait_text(wait: LinkWait) -> str:
    match wait:
        case LinkWait.EXTENSION:
            return translate(
                "JobList",
                "Its page is open in your browser. Start the download there again, and Moltrex "
                "continues where it stopped.",
            )
        case LinkWait.BROWSER:
            return translate(
                "JobList",
                "Start the download again in your browser. If Moltrex's extension is there, it "
                "continues where it stopped.",
            )
        case LinkWait.PRIVATE:
            return translate(
                "JobList",
                "It came from a private window. Start the download there again, and Moltrex "
                "continues where it stopped.",
            )


def fix_label(fix: Fix, *, has_page: bool = False) -> str:
    """The button an error card offers, in the UI's words (golden rule 6). An ellipsis means a
    dialog follows. `has_page`: Moltrex knows which page the link came from (D73)."""
    match fix:
        case Fix.RETRY:
            return translate("JobList", "Try again")
        case Fix.RESTART:
            return translate("JobList", "Start over")
        case Fix.OPEN_IN_BROWSER:
            if has_page:
                return translate("JobList", "Get a new link")
            return translate("JobList", "Open in browser")
        case Fix.ENTER_PASSWORD:
            return translate("JobList", "Sign in…")
        case Fix.CHOOSE_FOLDER:
            return translate("JobList", "Change folder…")
        case Fix.PROXY_SETTINGS:
            return translate("JobList", "Proxy settings…")
        case Fix.REPORT_BUG:
            return translate("JobList", "Copy a bug report")


#: The fixes this build can carry out. A fix whose screen doesn't exist yet would still show
#: its explanation, but no button (golden rule 7). Today every fix has one.
READY_FIXES = frozenset(
    {
        Fix.RETRY,
        Fix.ENTER_PASSWORD,
        Fix.RESTART,
        Fix.OPEN_IN_BROWSER,
        Fix.CHOOSE_FOLDER,
        Fix.PROXY_SETTINGS,
        Fix.REPORT_BUG,
    }
)

#: Fixes the user carries out somewhere else (freeing space, a folder's permissions, the proxy,
#: a site that was only down for a moment): the card offers "Try again" beside them for when
#: that's done.
RETRY_TOO = frozenset({Fix.CHOOSE_FOLDER, Fix.PROXY_SETTINGS, Fix.REPORT_BUG, Fix.OPEN_IN_BROWSER})


class Role(enum.IntEnum):
    JOB_ID = Qt.ItemDataRole.UserRole + 1
    NAME = enum.auto()
    STATE_KEY = enum.auto()
    STATUS_TEXT = enum.auto()
    BADGE = enum.auto()
    SIZE_TEXT = enum.auto()
    DONE_TEXT = enum.auto()
    FRACTION = enum.auto()  # 0..1, or -1 when the total is unknown
    PERCENT_TEXT = enum.auto()
    SPEED_TEXT = enum.auto()
    ETA_TEXT = enum.auto()
    HOST = enum.auto()
    URL = enum.auto()
    FOLDER = enum.auto()  # where it's saved, as people say it: "~/Downloads/Programs"
    ADDED_AT = enum.auto()  # seconds since the epoch; QML formats it in the user's locale
    ERROR_MESSAGE = enum.auto()
    ERROR_ACTION = enum.auto()
    FIX_KEY = enum.auto()
    FIX_LABEL = enum.auto()
    SPEED_LIMIT = enum.auto()  # KiB/s, 0 = none (D39)
    FIX_READY = enum.auto()  # the error card's button works in this build
    CAN_PAUSE = enum.auto()
    CAN_RESUME = enum.auto()  # paused; a failed one is retried through its fix button
    CAN_CANCEL = enum.auto()  # anything unfinished; a finished one can only be removed
    FILE_URL = enum.auto()  # the finished file as a file:// URL, for Open; "" until there is one
    FOLDER_URL = enum.auto()  # its folder, for Open folder
    ERROR_DETAIL = enum.auto()  # the raw facts under "Details" ("HTTP 403"); never secrets (rule 4)
    CATEGORY = enum.auto()  # what kind of file: "videos", "other" (D30's categories, by its name)
    RETRY_TOO = enum.auto()  # the error card also offers "Try again" (see RETRY_TOO)
    QUEUE_RANK = enum.auto()  # 0, 1, 2…: its place in the whole queue, what the views sort by
    QUEUE_AHEAD = enum.auto()  # waiting downloads that start before this one; -1: not waiting
    QUEUE_BEHIND = enum.auto()  # waiting downloads that start after it; -1: not waiting


ROLE_NAMES: dict[int, QByteArray] = {
    role: QByteArray(
        "".join(
            p if i == 0 else p.title() for i, p in enumerate(role.name.lower().split("_"))
        ).encode()
    )
    for role in Role
}

#: Everything a row shows. Its queue rank is announced only when it really changes, because
#: the views re-sort on it (see `JobListModel._reline`).
ROW_ROLES = [r for r in Role if r is not Role.QUEUE_RANK]

#: The roles that change with every progress update: only these are re-read by the views.
PROGRESS_ROLES = [Role.DONE_TEXT, Role.FRACTION, Role.PERCENT_TEXT, Role.SPEED_TEXT, Role.ETA_TEXT,
                  Role.SIZE_TEXT, Role.STATUS_TEXT]  # fmt: skip


@dataclass(slots=True)
class _Row:
    job: Job
    seq: int  # the newest event this row reflects
    speed: float = 0.0  # bytes per second, from the latest progress
    retrying: bool = False
    link_wait: LinkWait | None = None  # the user is getting a new link for it (D73)
    rank: int = -1  # its place in the queue, and among the waiting downloads (`_reline`)
    ahead: int = -1
    behind: int = -1


class JobListModel(QAbstractListModel):
    """Every download. Feed it `load()` once, then the bridge's signals.

    Its rows never move: a new queue order changes each row's QUEUE_RANK, and the views
    (`JobFilter`) sort by it. A moved row, or a layout change, reaches QML through
    QSortFilterProxyModel as "anything may have changed" (it drops the hint), and QML rebuilds
    every delegate for that: the inspector replayed its slide-in at each "Move up". A re-sort
    the proxy makes itself carries `VerticalSortHint`, and QML keeps its delegates for it."""

    #: membership or a state changed: counts and filters need another look
    statesChanged = Signal()
    #: a progress batch was applied: totals moved
    progressed = Signal()
    #: this download just finished (not one that was already done when loaded)
    finished = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[_Row] = []
        self._rules = DEFAULT_RULES  # the user's organise lists, once the settings are in
        self._loaded = False
        self._early: list[tuple[int, CoreEvent]] = []  # events that beat the snapshot

    # --- Qt's side ---------------------------------------------------------------------------

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008 - Qt's API
        return 0 if parent.isValid() else len(self._rows)

    def roleNames(self) -> dict[int, QByteArray]:
        return ROLE_NAMES

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            role = Role.NAME
        if role == Role.CATEGORY:
            return self._rules.category_for(fmt.display_name(row.job.filename, row.job.url))
        return _value(row, role)

    # --- feeding it --------------------------------------------------------------------------

    @property
    def loaded(self) -> bool:
        return self._loaded

    def load(self, jobs: list[Job], seq: int) -> None:
        """The snapshot from `list_jobs`, taken when the event stream was at `seq`."""
        self.beginResetModel()
        self._rows = [_Row(job, seq) for job in sorted(jobs, key=_order)]
        self._loaded = True
        self._reline(announce=False)
        self.endResetModel()
        early, self._early = self._early, []
        for event_seq, event in early:
            if event_seq > seq:  # the snapshot already includes the older ones
                self._apply(event_seq, event)
        self.statesChanged.emit()
        self.progressed.emit()

    @Slot(object, object)
    def apply(self, seq: int, event: CoreEvent) -> None:
        if not self._loaded:
            self._early.append((seq, event))
            return
        self._apply(seq, event)

    @Slot(object)
    def apply_progress(self, batch: list[tuple[int, JobProgress]]) -> None:
        if not self._loaded:
            self._early.extend(batch)
            return
        for seq, update in batch:
            self._progress(seq, update)
        self.progressed.emit()

    def set_rules(self, rules: OrganiseRules) -> None:
        """The user's organise lists decide each file's category: a changed list re-sorts the
        sidebar's counts and filters."""
        if rules == self._rules:
            return
        self._rules = rules
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 0),
                                  [int(Role.CATEGORY)])  # fmt: skip
        self.statesChanged.emit()

    def await_link(self, job_id: str, wait: LinkWait) -> None:
        """The user is getting a new link for this failed download: its card says how it goes
        on, until it does."""
        if (i := self._find(job_id)) is not None and self._rows[i].job.state is JobState.FAILED:
            self._rows[i].link_wait = wait
            self._changed(i)

    # --- reading it --------------------------------------------------------------------------

    def job(self, job_id: str) -> Job | None:
        i = self._find(job_id)
        return None if i is None else self._rows[i].job

    def total_speed(self) -> float:
        return sum(r.speed for r in self._rows if r.job.state in ACTIVE_STATES)

    def count(self, key: StateKey) -> int:
        return sum(1 for r in self._rows if STATE_KEY[r.job.state] is key)

    def category_counts(self) -> dict[str, int]:
        """How many downloads of each kind: {"videos": 3, "other": 1}; kinds with none are
        left out."""
        counts: dict[str, int] = {}
        for row in self._rows:
            key = self._rules.category_for(fmt.display_name(row.job.filename, row.job.url))
            counts[key] = counts.get(key, 0) + 1
        return counts

    # --- the work ----------------------------------------------------------------------------

    def _apply(self, seq: int, event: CoreEvent) -> None:
        match event:
            case JobAdded(job=job) | JobChanged(job=job):
                self._upsert(seq, job)
            case JobRemoved(job_id=job_id):
                if (i := self._find(job_id)) is not None:
                    self.beginRemoveRows(QModelIndex(), i, i)
                    del self._rows[i]
                    self.endRemoveRows()
                    self._reline()
                    self.statesChanged.emit()
            case QueueReordered(order=order):
                rank = {job_id: n for n, job_id in enumerate(order)}
                for row in self._rows:  # the core's positions, as it saved them
                    if (at := rank.get(row.job.id)) is not None and at != row.job.position:
                        row.job = replace(row.job, position=at)
                self._reline()
                self.statesChanged.emit()
            case JobRetrying(job_id=job_id):
                if (i := self._find(job_id)) is not None:
                    row = self._rows[i]
                    row.speed, row.retrying = 0.0, True
                    self._changed(i)
            case JobProgress():
                self._progress(seq, event)  # only replayed early ones come this way
            case _:
                pass  # settings and login prompts are the controller's business

    def _upsert(self, seq: int, job: Job) -> None:
        i = self._find(job.id)
        if i is None:
            at = next(
                (n for n, r in enumerate(self._rows) if _order(r.job) > _order(job)),
                len(self._rows),
            )
            row = _Row(job, seq)
            self.beginInsertRows(QModelIndex(), at, at)
            self._rows.insert(at, row)
            # Ranked before the views see it: unranked, it would sort to the top and then
            # glide down to its place, and a click during that glide could land on two rows.
            moved, shifted = self._recount()
            self.endInsertRows()
            self._announce(moved - {id(row)}, shifted - {id(row)})
            self.statesChanged.emit()
            return
        row = self._rows[i]
        moved = job.position != row.job.position
        renamed = job.filename != row.job.filename  # its name decides its category
        state_changed = job.state is not row.job.state
        just_finished = state_changed and job.state is JobState.DONE
        row.job, row.seq, row.retrying = job, max(row.seq, seq), False
        if job.state is not JobState.FAILED:
            row.link_wait = None
        if job.state not in ACTIVE_STATES:
            row.speed = 0.0
        self._changed(i)
        if state_changed or moved:
            self._reline()
        if state_changed or moved or renamed:
            self.statesChanged.emit()
        if just_finished:
            self.finished.emit(job.id)

    def _progress(self, seq: int, update: JobProgress) -> None:
        i = self._find(update.job_id)
        if i is None:
            return
        row = self._rows[i]
        if seq <= row.seq or row.job.state not in ACTIVE_STATES:
            return  # older than what the row shows, or the job has stopped since
        total = row.job.size_total if update.size_total is None else update.size_total
        row.job = replace(row.job, size_done=update.size_done, size_total=total)
        row.seq, row.speed, row.retrying = seq, update.speed_bps, False
        self._changed(i, PROGRESS_ROLES)

    def _reline(self, *, announce: bool = True) -> None:
        """Recount each download's place: in the queue (QUEUE_RANK) and among the waiting ones
        (QUEUE_AHEAD/BEHIND), after the order, the membership or a state changed; never on
        progress, which moves nothing."""
        moved, shifted = self._recount()
        if announce:
            self._announce(moved, shifted)

    def _recount(self) -> tuple[set[int], set[int]]:
        """Set every row's place; returns the rows (by `id`) whose rank changed, and those
        whose place in the waiting line did."""
        queue = sorted(self._rows, key=lambda r: _order(r.job))
        waiting = sum(1 for r in queue if r.job.state is JobState.QUEUED)
        ahead = 0
        moved: set[int] = set()  # rows whose rank changed: the views re-sort for these
        shifted: set[int] = set()  # rows whose place in the waiting line changed
        for rank, row in enumerate(queue):
            if row.job.state is JobState.QUEUED:
                place = (ahead, waiting - ahead - 1)
                ahead += 1
            else:
                place = (-1, -1)
            if row.rank != rank:
                row.rank = rank
                moved.add(id(row))
            if (row.ahead, row.behind) != place:
                row.ahead, row.behind = place
                shifted.add(id(row))
        return moved, shifted

    def _announce(self, moved: set[int], shifted: set[int]) -> None:
        """One announcement per kind. The rank only for rows whose rank changed: the views
        re-sort on it, and a row whose rank changed glides to its new place."""
        line = [Role.QUEUE_AHEAD, Role.QUEUE_BEHIND]
        for ids, roles in ((moved, [Role.QUEUE_RANK, *line]), (shifted - moved, line)):
            if at := [i for i, row in enumerate(self._rows) if id(row) in ids]:
                self.dataChanged.emit(self.index(at[0], 0), self.index(at[-1], 0),
                                      [int(r) for r in roles])  # fmt: skip

    def queue_ids(self) -> list[str]:
        """Every download, in queue order."""
        return [r.job.id for r in self._queue()]

    def waiting_ids(self) -> list[str]:
        """The waiting downloads, first to start first."""
        return [r.job.id for r in self._queue() if r.job.state is JobState.QUEUED]

    def _queue(self) -> list[_Row]:
        return sorted(self._rows, key=lambda r: r.rank)

    def _changed(self, i: int, roles: list[Role] | None = None) -> None:
        """Announce a row's new look. Never its rank by default: the views re-sort on that."""
        index = self.index(i, 0)
        self.dataChanged.emit(index, index, [int(r) for r in (roles or ROW_ROLES)])

    def _find(self, job_id: str) -> int | None:
        # A linear scan: a few hundred rows cost microseconds, and an index would have to be
        # kept right through every insert, removal and re-sort.
        for i, row in enumerate(self._rows):
            if row.job.id == job_id:
                return i
        return None


def file_url(path: Path) -> str:
    """A local path as the URL QML opens: always fully encoded (a space is %20, a # is %23),
    so a file named "My #1.iso" can't be read as a link with a fragment."""
    return QUrl.fromLocalFile(str(path)).toString(QUrl.ComponentFormattingOption.FullyEncoded)


def _order(job: Job) -> tuple[int, float]:
    return (job.position, job.created_at)


def _value(row: _Row, role: int) -> Any:
    job = row.job
    match role:
        case Role.JOB_ID:
            return job.id
        case Role.NAME:
            return fmt.display_name(job.filename, job.url)
        case Role.STATE_KEY:
            return STATE_KEY[job.state].value
        case Role.STATUS_TEXT:
            return _status(row)
        case Role.BADGE:
            return fmt.type_badge(fmt.display_name(job.filename, job.url))
        case Role.SIZE_TEXT:
            return fmt.size(job.size_total)
        case Role.DONE_TEXT:
            return fmt.done_of(job.size_done, job.size_total) if job.size_done else ""
        case Role.FRACTION:
            fraction = 1.0 if job.state is JobState.DONE else job.fraction_done
            return -1.0 if fraction is None else fraction
        case Role.PERCENT_TEXT:
            if job.state is JobState.QUEUED and not job.size_done:
                return ""
            return fmt.percent(1.0 if job.state is JobState.DONE else job.fraction_done)
        case Role.SPEED_TEXT:
            return fmt.speed(row.speed) if job.state in ACTIVE_STATES else ""
        case Role.ETA_TEXT:
            if job.state not in ACTIVE_STATES or row.speed < 1 or job.size_total is None:
                return ""
            return fmt.eta((job.size_total - job.size_done) / row.speed)
        case Role.HOST:
            return fmt.host(job.url)
        case Role.URL:
            return job.url
        case Role.FOLDER:
            return fmt.folder(job.target_dir) if job.target_dir else ""
        case Role.ADDED_AT:
            return job.created_at
        case Role.ERROR_MESSAGE:
            return say(job.error.message) if job.error else ""
        case Role.ERROR_ACTION:
            if row.link_wait is not None:
                return _link_wait_text(row.link_wait)
            return say(job.error.action) if job.error else ""
        case Role.FIX_KEY:
            return job.error.fix.value if job.error else ""
        case Role.FIX_LABEL:
            return fix_label(job.error.fix, has_page=has_page(job)) if job.error else ""
        case Role.SPEED_LIMIT:
            return job.speed_limit
        case Role.ERROR_DETAIL:
            return job.error.detail if job.error else ""
        case Role.FIX_READY:
            return job.error is not None and job.error.fix in READY_FIXES
        case Role.RETRY_TOO:
            return job.error is not None and job.error.fix in RETRY_TOO
        case Role.QUEUE_RANK:
            return row.rank
        case Role.QUEUE_AHEAD:
            return row.ahead
        case Role.QUEUE_BEHIND:
            return row.behind
        case Role.CAN_PAUSE:
            return job.state in (JobState.QUEUED, JobState.RUNNING)
        case Role.CAN_RESUME:
            return job.state is JobState.PAUSED
        case Role.CAN_CANCEL:
            return job.state is not JobState.DONE
        case Role.FILE_URL:
            if job.state is not JobState.DONE or not job.filename or not job.target_dir:
                return ""
            return file_url(Path(job.target_dir) / job.filename)
        case Role.FOLDER_URL:
            if job.state is not JobState.DONE or not job.target_dir:
                return ""
            return file_url(Path(job.target_dir))
        case _:
            return None


def _status(row: _Row) -> str:
    job = row.job
    match job.state:
        case JobState.RUNNING:
            if row.retrying:
                return translate("JobList", "Trying again soon")
            return translate("JobList", "Downloading")
        case JobState.VERIFYING:
            return translate("JobList", "Checking")
        case JobState.QUEUED:
            return translate("JobList", "Up next")
        case JobState.PAUSED:
            return translate("JobList", "Paused")
        case JobState.DONE:
            return translate("JobList", "Finished")
        case JobState.FAILED:
            if row.link_wait is not None:
                return translate("JobList", "Waiting for link")
            if job.error is not None and job.error.fix is Fix.ENTER_PASSWORD:
                return translate("JobList", "Sign-in needed")
            return translate("JobList", "Needs attention")


class JobFilter(QSortFilterProxyModel):
    """What a view shows: a state group ("all", "active", ...) and a category ("" = all), plus
    a search of names and websites; or one job by id."""

    groupChanged = Signal()
    categoryChanged = Signal()
    searchChanged = Signal()
    jobIdChanged = Signal()

    GROUPS: ClassVar[frozenset[str]] = frozenset({"all", *(k.value for k in StateKey)})

    def __init__(
        self, source: JobListModel, parent: QObject | None = None, *, single: bool = False
    ) -> None:
        """`single`: the inspector's filter, showing the one job `jobId` names, and nothing
        at all while no job is picked (never "everything")."""
        super().__init__(parent)
        self._single = single
        self._group = "all"
        self._category = ""
        self._search = ""
        self._job_id = ""
        # Qt's dynamic filtering re-checks a row whenever it changes, appears or the list is
        # reset, so a download that pauses leaves the "Active" view by itself. Rows come in
        # queue order through a sort the proxy makes itself (see `JobListModel`).
        self.setSourceModel(source)
        self.setSortRole(int(Role.QUEUE_RANK))
        self.sort(0)

    def _get_group(self) -> str:
        return self._group

    def _set_group(self, group: str) -> None:
        if group not in self.GROUPS or group == self._group:
            return
        self.beginFilterChange()
        self._group = group
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.groupChanged.emit()

    def _get_category(self) -> str:
        return self._category

    def _set_category(self, category: str) -> None:
        if category == self._category:
            return
        self.beginFilterChange()
        self._category = category
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.categoryChanged.emit()

    def _get_search(self) -> str:
        return self._search

    def _set_search(self, text: str) -> None:
        text = text.strip()
        if text == self._search:
            return
        self.beginFilterChange()
        self._search = text
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.searchChanged.emit()

    def _get_job_id(self) -> str:
        return self._job_id

    def _set_job_id(self, job_id: str) -> None:
        if job_id == self._job_id:
            return
        self.beginFilterChange()
        self._job_id = job_id
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.jobIdChanged.emit()

    group = QtProperty(str, _get_group, _set_group, notify=groupChanged)
    category = QtProperty(str, _get_category, _set_category, notify=categoryChanged)
    search = QtProperty(str, _get_search, _set_search, notify=searchChanged)
    jobId = QtProperty(str, _get_job_id, _set_job_id, notify=jobIdChanged)

    def filterAcceptsRow(self, source_row: int, source_parent: Index) -> bool:
        model = self.sourceModel()
        index = model.index(source_row, 0, source_parent)
        if self._single or self._job_id:  # an empty jobId matches no job: nothing shows
            return model.data(index, Role.JOB_ID) == self._job_id
        if self._group != "all" and model.data(index, Role.STATE_KEY) != self._group:
            return False
        if self._category and model.data(index, Role.CATEGORY) != self._category:
            return False
        if self._search:
            wanted = self._search.casefold()
            return any(
                wanted in str(model.data(index, role)).casefold() for role in (Role.NAME, Role.HOST)
            )
        return True

    @Slot(str, result=int)
    def rowOf(self, job_id: str) -> int:
        """Where a download is in this view now, or -1. The list asks this rather than trusting
        its `currentIndex`, which a re-sort doesn't move."""
        for row in range(self.rowCount()):
            if self.data(self.index(row, 0), Role.JOB_ID) == job_id:
                return row
        return -1
