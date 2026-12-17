# SPDX-License-Identifier: GPL-3.0-or-later
"""`AppController`: everything QML can ask for, in one object (D40).

QML calls its slots ("pause this", "add these links"); it turns each into a `CoreAPI` command
sent through `CoreRunner.call` (golden rule 2). The answer comes back on the core thread, so
`Relay` carries it to the Qt thread before anything touches Qt. A command the core refuses comes
back as `notice`: the core's own plain sentence (golden rule 6), shown as a toast.

It also keeps the window's totals (speed, counts), the speed graph's history (a fixed-size
ring of one sample per second, so a week-long session uses exactly as much memory as a minute),
and the status bar's free space. That one is asked off the Qt thread: on a network drive that
went away, the answer can take a minute, and the window must not freeze meanwhile.
"""

from __future__ import annotations

import logging
import os
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Concatenate, Protocol

from PySide6.QtCore import Property as QtProperty
from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from moltrex.browser.pages import is_web_page, page_of
from moltrex.core.api import CoreAPI
from moltrex.core.errors import CoreError
from moltrex.core.events import CoreEvent, JobAdded, SettingsChanged
from moltrex.core.job import Job, JobState
from moltrex.core.organise import CATEGORIES, DEFAULT_RULES, OrganiseRules
from moltrex.core.redact import redact_url
from moltrex.core.settings import (
    SECTIONS,
    Settings,
    Value,
    rule_for,
    to_document,
    why_invalid,
)
from moltrex.platform import autostart, disks, paths, proxy
from moltrex.platform.instance import ACTIVATION_TOKEN
from moltrex.ui import format as fmt
from moltrex.ui import report
from moltrex.ui.links import scan_links
from moltrex.ui.models import JobListModel, LinkWait, StateKey, file_url
from moltrex.ui.words import say, translate

log = logging.getLogger(__name__)

#: What the Settings page shows next to each option, and the bounds its fields keep to: read
#: from the core's own rules, so the page and the core can't disagree (D46).
_DEFAULTS = to_document(Settings())
_RULES: dict[str, dict[str, dict[str, object]]] = {
    section: {
        key: {
            "kind": (rule := rule_for(section, key)).kind,
            "lo": rule.lo,
            "hi": rule.hi,
            "choices": list(rule.choices),
        }
        for key in _DEFAULTS[section]
    }
    for section in SECTIONS
}

HISTORY_SECONDS = 120  # the graph's "2 min" view
SAMPLE_MS = 1000
SPACE_CHECK_MS = 15_000  # free space moves slowly; downloads finishing also trigger a check


class Commands(Protocol):
    """`CoreRunner.call`: run a CoreAPI method on the core thread, get a Future back."""

    def __call__[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Future[T]: ...


#: Asks a browser's extension to open the page a download came from, and from then on takes a
#: link clicked there as that download's new one (`BrowserSide.new_link`, D73). Resolves to
#: whether the page was opened.
LinkOpener = Callable[[Job], "Future[bool]"]


class Relay(QObject):
    """Runs a callback on the Qt thread when a Future (completed on any thread) is done."""

    _done = Signal(object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._done.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def when_done[T](self, future: Future[T], callback: Callable[[Future[T]], None]) -> None:
        future.add_done_callback(lambda f: self._done.emit(callback, f))

    @Slot(object, object)
    def _run(self, callback: Callable[[Future[Any]], None], future: Future[Any]) -> None:
        callback(future)


class AppController(QObject):
    notice = Signal(str)  # a sentence for a toast
    showRequested = Signal()  # a second launch asked for the window (D35)
    totalsChanged = Signal()
    historyChanged = Signal()
    settingsChanged = Signal()
    spaceChanged = Signal()
    #: name, file URL, folder URL: a download finished while Moltrex ran (the toast)
    downloadFinished = Signal(str, str, str)
    #: the sidebar's categories and their counts changed (not on every progress tick)
    categoriesChanged = Signal()
    #: links dropped on the window, one per line: the Add dialog opens with them
    linksDropped = Signal(str)
    #: start on login was switched (here, or re-read after System Settings changed it)
    autostartChanged = Signal()
    #: the desktop's proxy was read again (Settings → Network & proxy shows it)
    systemProxyChanged = Signal()
    _show = Signal(str)

    def __init__(
        self, model: JobListModel, commands: Commands, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._model = model
        self._commands = commands
        self._relay = Relay(self)
        self._history: deque[float] = deque([0.0] * HISTORY_SECONDS, maxlen=HISTORY_SECONDS)
        model.statesChanged.connect(self.totalsChanged)
        self._category_counts: list[dict[str, object]] = []
        model.statesChanged.connect(self._recount_categories)
        model.modelReset.connect(self._recount_categories)
        model.progressed.connect(self.totalsChanged)
        model.modelReset.connect(self.totalsChanged)
        self._show.connect(self._bring_forward, Qt.ConnectionType.QueuedConnection)
        self._sampler = QTimer(self)
        self._sampler.setInterval(SAMPLE_MS)
        self._sampler.timeout.connect(self.sample)
        self._sampler.start()
        model.finished.connect(self._on_finished)
        self._settings: Settings | None = None
        self._link_opener: LinkOpener | None = None
        #: How a web page opens in the desktop's browser (tests swap it: no real browser).
        self.open_page: Callable[[str], object] = lambda url: QDesktopServices.openUrl(QUrl(url))
        #: How quitApp quits (tests swap it: a real quit would end their event loops too).
        self.quit_app: Callable[[], None] = end_event_loop
        self._free: int | None = None
        self._disk = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moltrex-space")
        self._space_pending = False
        self._stopped = False
        self._space_timer = QTimer(self)
        self._space_timer.setInterval(SPACE_CHECK_MS)
        self._space_timer.timeout.connect(self.check_space)
        self._space_timer.start()
        self._system_proxy = ""  # read when Settings shows it, not at startup

    # --- commands ----------------------------------------------------------------------------

    def run[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> None:
        """Send a command; a refusal becomes a `notice`, anything else is logged."""
        try:
            future = self._commands(method, *args, **kwargs)
        except RuntimeError as exc:  # the core has stopped (the app is closing)
            log.warning("command %s not sent: %s", method.__name__, exc)
            return
        self._relay.when_done(future, self._report)

    def run_then[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        on_result: Callable[[Future[T]], None],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> None:
        """Send a command and hand its successful result to `on_result` on the Qt thread."""
        try:
            future = self._commands(method, *args, **kwargs)
        except RuntimeError as exc:
            log.warning("command %s not sent: %s", method.__name__, exc)
            return

        def done(f: Future[T]) -> None:
            if f.exception() is None:
                on_result(f)
            else:
                self._report(f)

        self._relay.when_done(future, done)

    def _report(self, future: Future[Any]) -> None:
        exc = future.exception()
        if exc is None:
            return
        if isinstance(exc, CoreError):
            self.notice.emit(say(exc.words))
        else:
            log.error("a command failed", exc_info=exc)
            self.notice.emit(
                translate("Controller", "Moltrex couldn't do that. The log has the details.")
            )

    @Slot(str)
    def pause(self, job_id: str) -> None:
        self.run(CoreAPI.pause, job_id)

    @Slot(str)
    def resume(self, job_id: str) -> None:
        self.run(CoreAPI.resume, job_id)

    @Slot(str)
    def cancel(self, job_id: str) -> None:
        self.run(CoreAPI.cancel, job_id)

    @Slot(str)
    def remove(self, job_id: str) -> None:
        self.run(CoreAPI.remove, job_id)

    @Slot(str)
    def restart(self, job_id: str) -> None:
        self.run(CoreAPI.restart, job_id)

    def use_link_opener(self, opener: LinkOpener | None) -> None:
        self._link_opener = opener

    @Slot(str)
    def getNewLink(self, job_id: str) -> None:
        """The "Get a new link" fix (D73): open the page the download came from, so the user can
        click its link again. The extension opens it where it can, in the browser that's signed
        in there; otherwise the desktop's browser does. Never a private window's page, which
        would end up in the normal history."""
        job = self._model.job(job_id)
        if job is None or job.state is not JobState.FAILED:
            return

        def opened(future: Future[bool]) -> None:
            if future.exception() is None and future.result():
                self._model.await_link(job_id, LinkWait.EXTENSION)
            elif job.request.private:
                self._model.await_link(job_id, LinkWait.PRIVATE)
            else:
                if is_web_page(page := page_of(job)):
                    self.open_page(page)
                self._model.await_link(job_id, LinkWait.BROWSER)

        if self._link_opener is None:  # browsers can't reach Moltrex on this system
            asked: Future[bool] = Future()
            asked.set_result(False)
        else:
            asked = self._link_opener(job)
        self._relay.when_done(asked, opened)

    @Slot(str)
    def trashFile(self, job_id: str) -> None:
        """Take a finished download off the list and move its file to the Trash."""
        job = self._model.job(job_id)
        if job is None:
            said = translate("Controller", "The file is in the Trash now.")
        else:
            said = translate("Controller", "{name} is in the Trash now.").format(
                name=fmt.display_name(job.filename, job.url)
            )
        self.run_then(
            CoreAPI.remove,
            lambda _f: self.notice.emit(said),
            job_id,
            trash_file=True,
        )

    @Slot(str)
    def copyBugReport(self, job_id: str) -> None:
        """The "Copy a bug report" fix: the report on the clipboard, and where to paste it."""
        job = self._model.job(job_id)
        if job is None:
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(report.bug_report(job))
        self.notice.emit(
            translate(
                "Controller",
                "A bug report is on the clipboard. Paste it into a new issue at {address}.",
            ).format(address=report.ISSUES_URL.removeprefix("https://"))
        )

    @Slot(bool)
    def clearHistory(self, trash_files: bool) -> None:
        """Take every finished download off the list; with `trash_files`, their files go to
        the Trash too. A toast says what happened."""

        def done(future: Future[int]) -> None:
            self.notice.emit(_cleared(future.result(), moved=trash_files))

        self.run_then(CoreAPI.clear_finished, done, trash_files=trash_files)

    @Slot()
    def pauseAll(self) -> None:
        self.run(CoreAPI.pause_all)

    @Slot()
    def resumeAll(self) -> None:
        self.run(CoreAPI.resume_all)

    @Slot(str, int)
    def setSpeedLimit(self, job_id: str, kib_per_s: int) -> None:
        self.run(CoreAPI.set_speed_limit, job_id, kib_per_s)

    # --- the order of the waiting line ------------------------------------------------------
    # Only waiting downloads have a place that matters (running ones never stop for another,
    # D21), so each step passes the neighbouring *waiting* download, not just the next row,
    # which may be a finished one that the current view hides.

    @Slot(str)
    def moveUp(self, job_id: str) -> None:
        """One place earlier among the waiting downloads."""
        waiting = self._model.waiting_ids()
        if job_id in waiting and (at := waiting.index(job_id)) > 0:
            self._move_next_to(job_id, waiting[at - 1])

    @Slot(str)
    def moveDown(self, job_id: str) -> None:
        """One place later among the waiting downloads."""
        waiting = self._model.waiting_ids()
        if job_id in waiting and (at := waiting.index(job_id)) < len(waiting) - 1:
            self._move_next_to(job_id, waiting[at + 1], after=True)

    @Slot(str)
    def startNext(self, job_id: str) -> None:
        """First in the waiting line: it starts as soon as a download finishes or a slot
        frees up (nothing running is stopped for it)."""
        waiting = self._model.waiting_ids()
        if job_id in waiting and waiting[0] != job_id:
            self._move_next_to(job_id, waiting[0])

    def _move_next_to(self, job_id: str, other: str, *, after: bool = False) -> None:
        """Just before `other` in the queue (or just after it)."""
        # CoreAPI.move counts places in the queue without the moving download.
        rest = [i for i in self._model.queue_ids() if i != job_id]
        self.run(CoreAPI.move, [job_id], rest.index(other) + (1 if after else 0))

    @Slot(str, str)
    def changeFolder(self, job_id: str, folder_url: str) -> None:
        """Continue the download in another folder (the error card's "Change folder…")."""
        self.run(CoreAPI.change_folder, job_id, local_path(folder_url))

    @Slot(str, result="QVariantMap")
    def scanLinks(self, text: str) -> dict[str, int]:
        """What the Add dialog would queue, counted as the user types (`ui/links.py`)."""
        found = scan_links(text)
        return {"links": len(found.links), "skipped": found.skipped_lines}

    @Slot(result=str)
    def clipboardLinks(self) -> str:
        """The links on the clipboard, one per line ("" if none), for the Add dialog to start
        with (D44). Read only when the dialog opens, never watched: what people copy is their
        business until they come to add a download."""
        clipboard = QGuiApplication.clipboard()
        return "\n".join(scan_links(clipboard.text()).links) if clipboard is not None else ""

    @Slot(str, result=str)
    def placeText(self, place: str) -> str:
        """Where a choice in the dialog's "Save to" puts files, as people say it: a category
        key ("videos" -> "~/Downloads/Videos"), a folder URL, or "" for the download folder."""
        if place in CATEGORIES:
            return fmt.folder(self._folder() / CATEGORIES[place])
        return fmt.folder(local_path(place)) if place else fmt.folder(self._folder())

    @Slot(str, str, str, "QVariant", result="QVariantMap")
    def destination(
        self, name: str, place: str, folder_url: str, size: object
    ) -> dict[str, object]:
        """Where one file goes for a "Save to" choice, and the room left after it (the
        browser's question, D57): {"text": "Goes to ~/Downloads/Disk images. 41.2 GB free
        after.", "warning": False}. `warning` is True when the file won't fit."""
        text, warning = self._destination(name, place, folder_url, size)
        return {"text": text, "warning": warning}

    def _destination(
        self, name: str, place: str, folder_url: str, size: object
    ) -> tuple[str, bool]:
        # Room is known only for the download folder's disk: a picked folder gets its place.
        if place == "folder" and folder_url:
            text = translate("Controller", "Goes to {folder}.")
            return text.format(folder=fmt.folder(local_path(folder_url))), False
        if place in CATEGORIES:
            where = self._folder() / CATEGORIES[place]
        elif self._organise_on():
            where = self._folder() / self.organise_rules().folder_for(name)
        else:
            where = self._folder()
        folder = fmt.folder(where)
        if self._free is None:
            return translate("Controller", "Goes to {folder}.").format(folder=folder), False
        # From QML a size is a JS number: a float here, and -1 when it isn't known.
        if not isinstance(size, int | float) or isinstance(size, bool) or size < 0:
            text = translate("Controller", "Goes to {folder}. {free} free.")
            return text.format(folder=folder, free=fmt.size(self._free)), False
        if int(size) > self._free:
            text = translate("Controller", "Not enough room: {folder} has {free} free for {size}.")
            free, needed = fmt.size(self._free), fmt.size(int(size))
            return text.format(folder=folder, free=free, size=needed), True
        text = translate("Controller", "Goes to {folder}. {free} free after.")
        return text.format(folder=folder, free=fmt.size(self._free - int(size))), False

    def organise_rules(self) -> OrganiseRules:
        """Which folder each file type goes to (the settings' `[organise]`)."""
        return self._settings.organise.rules() if self._settings else DEFAULT_RULES

    @Slot(list, str)
    def drop(self, urls: list[str], text: str) -> None:
        """Something was dropped on the window: a browser's link comes as a URL plus its text,
        a selection as text. Links go to the Add dialog (`linksDropped`), so the user still
        chooses where they go; anything else gets a sentence saying why nothing happened."""
        found = scan_links("\n".join([*map(str, urls), text]))
        if found.links:
            self.linksDropped.emit("\n".join(found.links))
        elif any(QUrl(url).isLocalFile() for url in urls):
            self.notice.emit(
                translate(
                    "Controller",
                    "That file is already on your computer. Drop a link from a web page.",
                )
            )
        else:
            self.notice.emit(
                translate(
                    "Controller",
                    "There's no link in what you dropped. Drag a link from a web page.",
                )
            )

    @Slot(str, str, str, str, bool, result=int)
    def addDownloads(
        self, text: str, category: str, folder_url: str, filename: str, paused: bool
    ) -> int:
        """The Add dialog's "Add": queue every link in `text`. Where they go: a `category` key
        ("videos"), or a folder the user picked (`folder_url`), or neither (sorted by type).
        `filename` applies only to a single link. Returns how many were sent; the core says
        which it can't download."""
        links = scan_links(text).links
        name = filename.strip() if len(links) == 1 else ""
        for link in links:
            self.run(
                CoreAPI.add,
                link,
                filename=name or None,
                target_dir=local_path(folder_url) if folder_url else None,
                category=category or None,
                paused=paused,
            )
        return len(links)

    # --- events the window cares about -------------------------------------------------------

    @Slot(object, object)
    def on_event(self, _seq: int, event: CoreEvent) -> None:
        if isinstance(event, SettingsChanged):
            self.use_settings(event.settings)
        elif isinstance(event, JobAdded) and self._welcome():
            self.hideWelcome()  # the first download is in: the welcome has done its job

    def running(self) -> int:
        """Downloads moving right now (what keeps the computer awake, D50)."""
        return self._active()

    def keep_awake(self) -> bool:
        """Whether running downloads may keep the computer awake (off until settings load)."""
        return self._settings is not None and self._settings.app.keep_awake

    def use_settings(self, settings: Settings) -> None:
        """The settings the status line and graph describe (from the first load, then events)."""
        self._settings = settings
        self._model.set_rules(settings.organise.rules())
        self.settingsChanged.emit()
        self.check_space()

    def _on_finished(self, job_id: str) -> None:
        job = self._model.job(job_id)
        if job is None or not job.filename or not job.target_dir:
            return
        path = Path(job.target_dir) / job.filename
        self.downloadFinished.emit(
            fmt.display_name(job.filename, job.url),
            file_url(path),
            file_url(path.parent),
        )
        self.check_space()

    def request_show(self, activation_token: str = "") -> None:
        """Bring the window forward. Safe from any thread (the local socket's, D35)."""
        self._show.emit(activation_token)

    def _bring_forward(self, activation_token: str) -> None:
        """On the Qt thread. Qt's Wayland plugin activates with the token in the environment
        (and only then may a running app take the focus); it's set just for this one request,
        so no later activation, and no program Moltrex starts, inherits a used token."""
        if activation_token:
            os.environ[ACTIVATION_TOKEN] = activation_token
        try:
            self.showRequested.emit()  # Main.qml raises and activates the window
        finally:
            os.environ.pop(ACTIVATION_TOKEN, None)

    # --- totals and the speed graph ----------------------------------------------------------

    @Slot()
    def sample(self) -> None:
        self._history.append(self._model.total_speed())
        self.historyChanged.emit()

    def _folder(self) -> Path:
        chosen = self._settings.downloads.folder if self._settings else ""
        return Path(chosen).expanduser() if chosen else paths.downloads_dir()

    @Slot()
    def check_space(self) -> None:
        """Ask how much room the download folder has, on the disk thread (never twice at once)."""
        if self._space_pending or self._stopped:  # stopped: a late answer (settings) may still
            return  # arrive, and the disk thread is gone
        self._space_pending = True
        future = self._disk.submit(_free_bytes, self._folder())
        self._relay.when_done(future, self._got_space)

    def _got_space(self, future: Future[int | None]) -> None:
        self._space_pending = False
        free = future.result()
        if free != self._free:
            self._free = free
            self.spaceChanged.emit()

    def _space_text(self) -> str:
        where = fmt.folder(self._folder())
        if self._free is None:
            return where
        return translate("Controller", "{size} free in {folder}").format(
            size=fmt.size(self._free), folder=where
        )

    def _download_folder_text(self) -> str:
        return fmt.folder(self._folder())

    def _organise_on(self) -> bool:
        return self._settings.downloads.organise if self._settings else True

    def _start_paused(self) -> bool:
        return self._settings.downloads.start_paused if self._settings else False

    def _categories(self) -> list[dict[str, str]]:
        return [{"key": key, "label": label} for key, label in CATEGORIES.items()]

    def _recount_categories(self) -> None:
        counts = self._model.category_counts()
        listed: list[dict[str, object]] = [
            {"key": key, "label": label, "count": counts[key]}
            for key, label in CATEGORIES.items()
            if key in counts
        ]
        if listed != self._category_counts:
            self._category_counts = listed
            self.categoriesChanged.emit()

    def _categories_in_use(self) -> list[dict[str, object]]:
        return self._category_counts

    def _limit_text(self) -> str:
        limit = self._settings.speed.limit_kib_per_s if self._settings else 0
        return translate("Controller", "Total limit: {limit}").format(limit=fmt.speed_limit(limit))

    def _total_speed_text(self) -> str:
        return fmt.speed(self._model.total_speed()) or fmt.no_speed()

    def _peak_text(self) -> str:
        return fmt.speed(max(self._history)) or fmt.no_speed()

    def _history_list(self) -> list[float]:
        return list(self._history)

    def _active(self) -> int:
        return self._model.count(StateKey.ACTIVE)

    def _queued(self) -> int:
        return self._model.count(StateKey.QUEUED)

    def _paused(self) -> int:
        return self._model.count(StateKey.PAUSED)

    def _done(self) -> int:
        return self._model.count(StateKey.DONE)

    def _failed(self) -> int:
        return self._model.count(StateKey.FAILED)

    def _all(self) -> int:
        return self._model.rowCount()

    def _summary(self) -> str:
        """One line on how things stand: the status bar's left side and the tray's tooltip."""
        parts: list[str] = []
        if n := self._active():
            parts.append(translate("Controller", "%n downloading", None, n))
        if n := self._queued():
            parts.append(translate("Controller", "%n up next", None, n))
        if n := self._paused():
            parts.append(translate("Controller", "%n paused", None, n))
        if n := self._failed():
            if n == 1:
                parts.append(translate("Controller", "1 needs attention"))
            else:
                parts.append(translate("Controller", "%n need attention", None, n))
        if parts:
            return " · ".join(parts)
        if self._all():
            return translate("Controller", "All done")
        return translate("Controller", "Nothing downloading")

    def _close_action(self) -> str:
        return self._settings.app.close if self._settings else "ask"

    def _theme_mode(self) -> str:
        return self._settings.app.theme if self._settings else "system"

    def _settings_values(self) -> dict[str, dict[str, Value]]:
        return to_document(self._settings or Settings())

    def _settings_defaults(self) -> dict[str, dict[str, Value]]:
        return _DEFAULTS

    def _setting_rules(self) -> dict[str, dict[str, dict[str, object]]]:
        return _RULES

    def _autostart_supported(self) -> bool:
        return autostart.supported()

    def _autostart_on(self) -> bool:
        return autostart.supported() and autostart.is_enabled()

    def _config_folder_url(self) -> str:
        return file_url(paths.config_dir())

    def _log_folder_url(self) -> str:
        return file_url(paths.log_dir())

    def _welcome(self) -> bool:
        return self._settings is not None and not self._settings.app.welcomed

    @Slot()
    def hideWelcome(self) -> None:
        """The welcome card's Hide, or the first download added: it never comes back."""
        self.setSetting("app", "welcomed", True)

    @Slot(str)
    def setCloseAction(self, action: str) -> None:
        """Remember what closing the window does ("tray" or "quit"; "ask" asks again)."""
        self.setSetting("app", "close", action)

    # --- the Settings page (D46) ------------------------------------------------------------

    @Slot(str, str, "QVariant", result=str)
    def setSetting(self, section: str, key: str, value: object) -> str:
        """Change one option. Returns "" once it's sent, else why not in plain words, for the
        page to show under the option. The core checks again, saves and announces it; the
        page follows `settingsValues`, so it never shows a value that wasn't saved."""
        try:
            rule = rule_for(section, key)
        except KeyError:
            return translate("Controller", "Moltrex doesn't know that setting.")
        if rule.kind == "int" and isinstance(value, float) and value.is_integer():
            value = int(value)  # a QML number arrives as a float
        why = why_invalid(section, key, value)
        if why is not None:
            return say(why)
        self.run(CoreAPI.update_settings, {section: {key: value}})
        return ""

    @Slot(str, result=str)
    def setDownloadFolder(self, folder_url: str) -> str:
        """The folder dialog's answer for the download folder ("" = the system's again)."""
        return self.setSetting("downloads", "folder", local_path(folder_url) if folder_url else "")

    @Slot(bool)
    def setAutostart(self, on: bool) -> None:
        """Start on login (D45): the desktop's autostart entry is the setting itself."""
        try:
            if on:
                autostart.enable(autostart.launch_command())
            else:
                autostart.disable()
        except OSError as exc:
            log.warning("couldn't change the login start: %s", exc)
            self.notice.emit(
                translate("Controller", "Moltrex couldn't change what starts when you log in.")
            )
        self.autostartChanged.emit()

    @Slot()
    def refreshAutostart(self) -> None:
        """Read the entry again (System Settings may have changed it while Moltrex ran)."""
        self.autostartChanged.emit()

    @Slot(str)
    def chooseClose(self, action: str) -> None:
        """The close dialog's answer, remembered for next time. "quit" quits only once the
        answer is saved (or couldn't be), so stopping the core can't lose it."""
        if action != "quit":
            self.setCloseAction(action)
            return
        try:
            future = self._commands(CoreAPI.update_settings, {"app": {"close": action}})
        except RuntimeError as exc:
            log.warning("close choice not saved: %s", exc)
            self.quitApp()
            return

        def then(f: Future[Any]) -> None:
            self._report(f)
            self.quitApp()

        self._relay.when_done(future, then)

    @Slot()
    def quitApp(self) -> None:
        """Quit Moltrex (the tray's Quit, the close dialog, a window closed with no tray)."""
        self.quit_app()

    totalSpeedText = QtProperty(str, _total_speed_text, notify=totalsChanged)
    peakText = QtProperty(str, _peak_text, notify=historyChanged)
    speedHistory = QtProperty(list, _history_list, notify=historyChanged)
    activeCount = QtProperty(int, _active, notify=totalsChanged)
    queuedCount = QtProperty(int, _queued, notify=totalsChanged)
    pausedCount = QtProperty(int, _paused, notify=totalsChanged)
    doneCount = QtProperty(int, _done, notify=totalsChanged)
    failedCount = QtProperty(int, _failed, notify=totalsChanged)
    allCount = QtProperty(int, _all, notify=totalsChanged)
    summary = QtProperty(str, _summary, notify=totalsChanged)
    closeAction = QtProperty(str, _close_action, notify=settingsChanged)
    themeMode = QtProperty(str, _theme_mode, notify=settingsChanged)
    #: The first-run welcome card shows (until Hide or the first download; D53).
    welcome = QtProperty(bool, _welcome, notify=settingsChanged)
    settingsValues = QtProperty(dict, _settings_values, notify=settingsChanged)
    settingsDefaults = QtProperty(dict, _settings_defaults, constant=True)
    settingRules = QtProperty(dict, _setting_rules, constant=True)
    autostartSupported = QtProperty(bool, _autostart_supported, constant=True)
    autostartOn = QtProperty(bool, _autostart_on, notify=autostartChanged)
    configFolderUrl = QtProperty(str, _config_folder_url, constant=True)
    logFolderUrl = QtProperty(str, _log_folder_url, constant=True)
    spaceText = QtProperty(str, _space_text, notify=spaceChanged)
    limitText = QtProperty(str, _limit_text, notify=settingsChanged)
    downloadFolderText = QtProperty(str, _download_folder_text, notify=settingsChanged)
    organiseOn = QtProperty(bool, _organise_on, notify=settingsChanged)
    startPaused = QtProperty(bool, _start_paused, notify=settingsChanged)
    categories = QtProperty(list, _categories, constant=True)
    categoryCounts = QtProperty(list, _categories_in_use, notify=categoriesChanged)

    @Slot()
    def refreshSystemProxy(self) -> None:
        """Read the desktop's proxy again: Settings calls this as Network & proxy opens, so it
        shows what "Same as the desktop" does right now (a small file read, D49)."""
        text = describe_proxy(proxy.read())
        if text != self._system_proxy:
            self._system_proxy = text
            self.systemProxyChanged.emit()

    def _system_proxy_text(self) -> str:
        return self._system_proxy

    systemProxyText = QtProperty(str, _system_proxy_text, notify=systemProxyChanged)

    def stop(self) -> None:
        self._stopped = True
        self._sampler.stop()
        self._space_timer.stop()
        self._disk.shutdown(wait=False, cancel_futures=True)


def end_event_loop() -> None:
    """Quit, whatever is on screen (D75). Not `QGuiApplication.quit`: that first asks every window
    to close and gives up when one refuses, and ours refuse (closing hides them in the tray, or
    answers the browser's question). What has to happen on the way out, run_window and app.py do
    once the loop has ended."""
    QCoreApplication.exit(0)


def local_path(folder_url: str) -> str:
    """A folder from QML's folder dialog (a file:// URL) as the native path the core takes:
    Qt writes "C:/Users/x" where Windows says "C:\\Users\\x". A plain path passes through."""
    return str(Path(QUrl(folder_url).toLocalFile() or folder_url))


def _free_bytes(folder: Path) -> int | None:
    """Free space in `folder`, or in the nearest folder above it that exists (a download folder
    that isn't made yet still lives on some drive). None if nothing can be asked."""
    for candidate in (folder, *folder.parents):
        try:
            return disks.free_bytes(candidate)
        except OSError:
            continue
    return None


def _cleared(n: int, *, moved: bool) -> str:
    """The toast after "Clear history": how many went, and whether their files did too."""
    if n == 1:
        if moved:
            return translate(
                "Controller",
                "Cleared 1 finished download from the history and moved the file to the Trash.",
            )
        return translate("Controller", "Cleared 1 finished download from the history.")
    if moved and n:
        return translate(
            "Controller",
            "Cleared %n finished downloads from the history and moved the files to the Trash.",
            None,
            n,
        )
    return translate("Controller", "Cleared %n finished downloads from the history.", None, n)


def describe_proxy(found: proxy.SystemProxy) -> str:
    """One plain sentence for Settings: what "Same as the desktop" uses right now (D49)."""
    if found.script and not found.any:
        return translate(
            "Controller",
            "Your desktop uses a proxy script, which Moltrex can't read, so “Same as the "
            "desktop” connects directly.",
        )
    if not found.any:
        return translate("Controller", "Your desktop uses no proxy.")
    shown = found.https or found.http or found.socks
    return translate("Controller", "Your desktop's proxy is {address}.").format(
        address=redact_url(shown)
    )
