# SPDX-License-Identifier: GPL-3.0-or-later
"""The controller: QML's one door to the core (D40, golden rules 2 and 6)."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from typing import Any, Concatenate, cast

import pytest
from PySide6.QtCore import QUrl
from pytestqt.qtbot import QtBot

from moltrex.core.api import CoreAPI
from moltrex.core.errors import CoreError, TrashError
from moltrex.core.events import JobAdded, JobChanged, JobProgress, SettingsChanged
from moltrex.core.job import Job, JobState
from moltrex.core.runner import CoreNotRunningError
from moltrex.core.settings import Settings, with_changes
from moltrex.platform import paths
from moltrex.platform.proxy import SystemProxy
from moltrex.ui import format as fmt
from moltrex.ui.controller import HISTORY_SECONDS, AppController, describe_proxy
from moltrex.ui.models import JobListModel
from tests.ui.qt import args

MB = 1024**2


class FakeCommands:
    """Stands in for `CoreRunner.call`: records each command and answers it at once, from
    another thread when asked to (like the core does)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.options: list[dict[str, object]] = []  # each call's keyword arguments
        self.fail: dict[str, BaseException] = {}
        self.result: object = None
        self.stopped = False
        self.from_thread = False

    def __call__[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Future[T]:
        if self.stopped:
            raise CoreNotRunningError
        self.calls.append((method.__name__, args))
        self.options.append(dict(kwargs))
        future: Future[T] = Future()

        def answer() -> None:
            if (exc := self.fail.get(method.__name__)) is not None:
                future.set_exception(exc)
            else:
                future.set_result(cast(T, self.result))

        if self.from_thread:
            threading.Thread(target=answer).start()
        else:
            answer()
        return future


@pytest.fixture
def commands() -> FakeCommands:
    return FakeCommands()


@pytest.fixture
def model(qtbot: QtBot) -> JobListModel:
    del qtbot
    made = JobListModel()
    made.load([], seq=0)
    return made


@pytest.fixture
def controller(model: JobListModel, commands: FakeCommands) -> Iterator[AppController]:
    made = AppController(model, commands)
    yield made
    made.stop()


@pytest.mark.parametrize(
    ("slot", "method"),
    [
        ("pause", "pause"),
        ("resume", "resume"),
        ("cancel", "cancel"),
        ("remove", "remove"),
        ("restart", "restart"),
    ],
)
def test_each_job_action_becomes_its_core_command(
    controller: AppController, commands: FakeCommands, slot: str, method: str
) -> None:
    getattr(controller, slot)("job-1")
    assert commands.calls == [(method, ("job-1",))]


def test_the_whole_queue_actions(controller: AppController, commands: FakeCommands) -> None:
    controller.pauseAll()
    controller.resumeAll()
    controller.setSpeedLimit("j", 512)
    assert commands.calls == [
        ("pause_all", ()),
        ("resume_all", ()),
        ("set_speed_limit", ("j", 512)),
    ]


def test_moving_in_line_passes_the_next_waiting_download(
    controller: AppController, commands: FakeCommands, model: JobListModel
) -> None:
    """The queue is a, [done], b, [running], c: up and down step over the downloads that
    aren't waiting (a view may hide them), and the ends of the line stay put."""
    order = ["a", "done", "b", "run", "c"]
    states = {"done": JobState.DONE, "run": JobState.RUNNING}
    jobs = [
        replace(Job.create(f"https://x.test/{n}", now=1.0), id=n, position=i,
                state=states.get(n, JobState.QUEUED))
        for i, n in enumerate(order)
    ]  # fmt: skip
    model.load(jobs, seq=0)

    def moved_to() -> list[str]:
        """Where the last CoreAPI.move puts the download, as the queue's new order."""
        name, (ids, index) = commands.calls.pop()
        assert name == "move" and commands.calls == []
        assert isinstance(ids, list) and isinstance(index, int)
        rest = [n for n in order if n not in ids]
        return [*rest[:index], *ids, *rest[index:]]

    controller.moveUp("c")
    assert moved_to() == ["a", "done", "c", "b", "run"]
    controller.moveDown("a")
    assert moved_to() == ["done", "b", "a", "run", "c"]
    controller.startNext("c")
    assert moved_to() == ["c", "a", "done", "b", "run"]
    # The first can't go up or start sooner, the last can't go down, and downloads that
    # aren't waiting (or don't exist) have no place in line.
    no_ops = [("moveUp", "a"), ("moveDown", "c"), ("startNext", "a"),
              ("moveUp", "run"), ("moveDown", "done"), ("startNext", "gone")]  # fmt: skip
    for slot, job_id in no_ops:
        getattr(controller, slot)(job_id)
    assert commands.calls == []


def test_pasted_links_are_queued_one_by_one_sorted_by_type(
    controller: AppController, commands: FakeCommands
) -> None:
    text = "  https://a.test/1\nhttps://b.test/2   see https://c.test/3 \nhttps://a.test/1"
    assert controller.addDownloads(text, "", "", "ignored: several links", False) == 3
    assert [args for _, args in commands.calls] == [
        ("https://a.test/1",),
        ("https://b.test/2",),
        ("https://c.test/3",),
    ]
    plain = {"filename": None, "target_dir": None, "category": None, "paused": False}
    assert commands.options == [plain] * 3
    assert controller.addDownloads("   \nno links here", "", "", "", False) == 0
    assert len(commands.calls) == 3


def test_the_add_dialogs_choices_go_with_each_link(
    controller: AppController, commands: FakeCommands, tmp_path: Path
) -> None:
    controller.addDownloads("https://a.test/1", "videos", "", "  Holiday.mp4 ", True)
    folder = QUrl.fromLocalFile(str(tmp_path / "My stuff")).toString()
    controller.addDownloads("https://a.test/2 https://a.test/3", "", folder, "", False)
    assert commands.options == [
        {"filename": "Holiday.mp4", "target_dir": None, "category": "videos", "paused": True},
        {"filename": None, "target_dir": str(tmp_path / "My stuff"), "category": None,
         "paused": False},
        {"filename": None, "target_dir": str(tmp_path / "My stuff"), "category": None,
         "paused": False},
    ]  # fmt: skip


def test_the_dialog_counts_links_as_the_user_types(controller: AppController) -> None:
    assert controller.scanLinks("https://a.test/1\nthanks\nhttps://b.test/2") == {
        "links": 2,
        "skipped": 1,
    }
    assert controller.scanLinks("") == {"links": 0, "skipped": 0}


def test_what_the_add_dialog_shows_follows_the_settings(
    qtbot: QtBot, controller: AppController, tmp_path: Path
) -> None:
    assert controller.property("organiseOn") is True
    assert controller.property("startPaused") is False
    assert [c["key"] for c in controller.property("categories")][-1] == "other"
    assert controller.property("categories")[0] == {"key": "videos", "label": "Videos"}
    mine = tmp_path / "Mine"
    changed = replace(Settings().downloads, folder=str(mine), organise=False, start_paused=True)
    with qtbot.waitSignal(controller.settingsChanged):
        controller.use_settings(replace(Settings(), downloads=changed))
    assert controller.property("organiseOn") is False
    assert controller.property("startPaused") is True
    assert controller.property("downloadFolderText") == fmt.folder(mine)


def test_a_refusal_becomes_the_cores_own_sentence(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    commands.from_thread = True
    commands.fail["pause"] = CoreError("That download has already finished.")
    with qtbot.waitSignal(controller.notice) as blocker:
        controller.pause("j")
    assert args(blocker) == ["That download has already finished."]


def test_a_crash_is_logged_and_told_plainly(
    qtbot: QtBot,
    controller: AppController,
    commands: FakeCommands,
    caplog: pytest.LogCaptureFixture,
) -> None:
    commands.fail["remove"] = ValueError("internal detail")
    with qtbot.waitSignal(controller.notice) as blocker:
        controller.remove("j")
    assert args(blocker) == ["Moltrex couldn't do that. The log has the details."]
    assert "internal detail" not in args(blocker)[0]
    assert "a command failed" in caplog.text


def test_success_says_nothing(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    with qtbot.assertNotEmitted(controller.notice, wait=50):
        controller.resume("j")


def test_commands_after_the_core_stopped_are_dropped_quietly(
    controller: AppController, commands: FakeCommands, caplog: pytest.LogCaptureFixture
) -> None:
    commands.stopped = True
    with caplog.at_level(logging.WARNING):
        controller.pause("j")
        controller.run_then(CoreAPI.list_jobs, lambda _f: pytest.fail("never called"))
    assert caplog.text.count("not sent") == 2


def test_run_then_hands_the_result_over_on_the_qt_thread(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    commands.from_thread = True
    commands.result = ["the jobs"]
    got: list[tuple[object, bool]] = []
    controller.run_then(
        CoreAPI.list_jobs,
        lambda f: got.append((f.result(), threading.current_thread() is threading.main_thread())),
    )
    qtbot.waitUntil(lambda: bool(got))
    assert got == [(["the jobs"], True)]


def test_run_then_reports_a_failure_instead(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    commands.fail["list_jobs"] = CoreError("No.")
    with qtbot.waitSignal(controller.notice) as blocker:
        controller.run_then(CoreAPI.list_jobs, lambda _f: pytest.fail("never called"))
    assert args(blocker) == ["No."]


def test_show_requests_from_any_thread_arrive_on_the_qt_thread(
    qtbot: QtBot, controller: AppController
) -> None:
    on_main: list[bool] = []
    controller.showRequested.connect(
        lambda: on_main.append(threading.current_thread() is threading.main_thread())
    )
    thread = threading.Thread(target=controller.request_show)
    thread.start()
    thread.join()
    qtbot.waitUntil(lambda: bool(on_main))
    assert on_main == [True]


# --- totals and the graph --------------------------------------------------------------------


def running(url: str) -> Job:
    return replace(Job.create(url, now=1.0), state=JobState.RUNNING, size_total=100 * MB)


def test_totals_follow_the_model(
    qtbot: QtBot, controller: AppController, model: JobListModel
) -> None:
    a, b = running("https://a.test/a"), running("https://a.test/b")
    with qtbot.waitSignal(controller.totalsChanged):
        model.load([a, b, replace(Job.create("https://a.test/c", now=1.0))], seq=0)
    assert (controller.allCount, controller.activeCount, controller.queuedCount) == (3, 2, 1)
    assert (controller.pausedCount, controller.doneCount, controller.failedCount) == (0, 0, 0)
    assert controller.totalSpeedText == "0 B/s"
    with qtbot.waitSignal(controller.totalsChanged):
        model.apply_progress(
            [(1, JobProgress(a.id, 1, None, 1.5 * MB)), (2, JobProgress(b.id, 1, None, 0.5 * MB))]
        )
    assert controller.totalSpeedText == "2.00 MB/s"


def test_one_summary_line_for_the_status_bar_and_the_tray(
    controller: AppController, model: JobListModel
) -> None:
    assert controller.property("summary") == "Nothing downloading"
    a = running("https://a.test/a")
    waiting = Job.create("https://a.test/b", now=1.0)
    paused = replace(Job.create("https://a.test/c", now=1.0), state=JobState.PAUSED)
    failed = replace(Job.create("https://a.test/d", now=1.0), state=JobState.FAILED)
    done = replace(Job.create("https://a.test/e", now=1.0), state=JobState.DONE)
    model.load([a, waiting, paused, failed, done], seq=0)
    assert controller.property("summary") == (
        "1 downloading · 1 up next · 1 paused · 1 needs attention"
    )
    failed2 = replace(Job.create("https://a.test/f", now=1.0), state=JobState.FAILED)
    model.load([failed, failed2], seq=0)
    assert controller.property("summary") == "2 need attention"
    model.load([done], seq=0)
    assert controller.property("summary") == "All done"


def test_what_closing_the_window_does_is_a_setting(
    controller: AppController, commands: FakeCommands
) -> None:
    assert controller.property("closeAction") == "ask"  # before the settings arrive
    controller.use_settings(with_changes(Settings(), {"app": {"close": "tray"}}))
    assert controller.property("closeAction") == "tray"
    controller.setCloseAction("quit")
    assert commands.calls == [("update_settings", ({"app": {"close": "quit"}},))]


def test_the_graph_keeps_a_fixed_window_of_history(
    controller: AppController, model: JobListModel
) -> None:
    job = running("https://a.test/a")
    model.load([job], seq=0)
    assert controller.property("speedHistory") == [0.0] * HISTORY_SECONDS
    model.apply_progress([(1, JobProgress(job.id, 1, None, 3 * MB))])
    controller.sample()
    model.apply_progress([(2, JobProgress(job.id, 2, None, 1 * MB))])
    for _ in range(HISTORY_SECONDS * 3):  # a long session uses no more memory
        controller.sample()
    history = controller.property("speedHistory")
    assert len(history) == HISTORY_SECONDS
    assert history[-1] == 1 * MB
    assert controller.peakText == "1.00 MB/s"  # the 3 MB/s second has scrolled away


def test_the_peak_of_the_window(controller: AppController, model: JobListModel) -> None:
    job = running("https://a.test/a")
    model.load([job], seq=0)
    assert controller.peakText == "0 B/s"
    model.apply_progress([(1, JobProgress(job.id, 1, None, 3 * MB))])
    controller.sample()
    model.apply_progress([(2, JobProgress(job.id, 2, None, 1 * MB))])
    controller.sample()
    assert controller.peakText == "3.00 MB/s"


# --- folders, space and settings ---------------------------------------------------------------


def test_quitting_from_the_close_dialog_waits_for_the_answer_to_be_saved(
    qtbot: QtBot, model: JobListModel
) -> None:
    pending: list[Future[object]] = []

    def slow_core(method: object, *args: object, **kwargs: object) -> Future[object]:
        del method, args, kwargs
        pending.append(Future())
        return pending[-1]

    made = AppController(model, slow_core)  # type: ignore[arg-type]
    quits: list[bool] = []
    made.quit_app = lambda: quits.append(True)
    try:
        made.chooseClose("quit")
        qtbot.wait(50)
        assert quits == []  # not before the core has written it down
        pending[0].set_result(Settings())
        qtbot.waitUntil(lambda: quits == [True])
        made.chooseClose("quit")
        pending[1].set_exception(OSError("disk full"))  # unsaved: quits anyway, and says so
        with qtbot.waitSignal(made.notice):
            qtbot.waitUntil(lambda: quits == [True, True])
        made.chooseClose("tray")  # the tray: saved, nothing quits
        qtbot.wait(50)
        assert len(pending) == 3 and quits == [True, True]
    finally:
        made.stop()


def test_quitting_when_the_core_has_already_stopped(
    controller: AppController, commands: FakeCommands
) -> None:
    quits: list[bool] = []
    controller.quit_app = lambda: quits.append(True)
    commands.stopped = True
    controller.chooseClose("quit")
    assert quits == [True]


def test_settings_that_arrive_after_stop_are_harmless(controller: AppController) -> None:
    controller.stop()  # the window closed while the first settings were still on their way
    controller.use_settings(Settings())  # no disk thread to ask any more: nothing breaks
    assert controller.property("closeAction") == "ask"


def test_a_folder_from_the_dialog_becomes_a_path(
    controller: AppController, commands: FakeCommands, tmp_path: Path
) -> None:
    controller.changeFolder("j", QUrl.fromLocalFile(str(tmp_path)).toString())
    assert commands.calls == [("change_folder", ("j", str(tmp_path)))]


def test_the_status_line_knows_the_folder_and_its_free_space(
    qtbot: QtBot, controller: AppController, tmp_path: Path
) -> None:
    settings = Settings()
    settings = replace(settings, downloads=replace(settings.downloads, folder=str(tmp_path)))
    with qtbot.waitSignal(controller.spaceChanged, timeout=10_000):
        controller.use_settings(settings)
    text = controller.property("spaceText")
    assert text.endswith(f"free in {fmt.folder(tmp_path)}")
    assert text[0].isdigit()


def test_free_space_is_asked_where_the_folder_will_be() -> None:
    from moltrex.ui.controller import _free_bytes  # pyright: ignore[reportPrivateUsage]

    not_yet = Path(tempfile.gettempdir()) / "moltrex-never-made" / "Downloads"
    assert _free_bytes(not_yet) is not None  # measured on the drive it will live on


def test_the_total_limit_is_described(controller: AppController) -> None:
    assert controller.property("limitText") == "Total limit: none"
    settings = Settings()
    controller.use_settings(replace(settings, speed=replace(settings.speed, limit_kib_per_s=2048)))
    assert controller.property("limitText") == "Total limit: 2.00 MB/s"


def test_settings_changes_arrive_as_events(controller: AppController) -> None:
    settings = Settings()
    limited = replace(settings, speed=replace(settings.speed, limit_kib_per_s=512))
    controller.on_event(1, SettingsChanged(limited))
    assert controller.property("limitText") == "Total limit: 512 KB/s"


def test_a_finished_download_brings_its_toast(
    qtbot: QtBot, controller: AppController, model: JobListModel
) -> None:
    job = replace(running("https://a.test/x"), target_dir="/data/Get 100%")
    model.load([job], seq=0)
    done = replace(job, state=JobState.DONE, filename="My file.iso")
    with qtbot.waitSignal(controller.downloadFinished) as blocker:
        model.apply(1, JobChanged(done))
    name, file_url, folder_url = args(blocker)
    assert name == "My file.iso"
    assert Path(QUrl(file_url).toLocalFile()) == Path("/data/Get 100%") / "My file.iso"
    assert Path(QUrl(folder_url).toLocalFile()) == Path("/data/Get 100%")
    if os.name == "posix":  # one encoding everywhere: what the inspector's buttons get too
        assert file_url == "file:///data/Get%20100%25/My%20file.iso"
        assert folder_url == "file:///data/Get%20100%25"


# --- a second launch (D35) ----------------------------------------------------------------------


def test_a_second_launch_lends_its_focus_permission_for_one_request(
    qtbot: QtBot, controller: AppController, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_ACTIVATION_TOKEN", raising=False)
    seen: list[str | None] = []
    controller.showRequested.connect(lambda: seen.append(os.environ.get("XDG_ACTIVATION_TOKEN")))
    with qtbot.waitSignal(controller.showRequested):
        controller.request_show("kwin-123")  # Qt's Wayland plugin reads it while activating
    with qtbot.waitSignal(controller.showRequested):
        controller.request_show()  # none this time: the old one must not be reused
    assert seen == ["kwin-123", None]
    assert "XDG_ACTIVATION_TOKEN" not in os.environ  # nothing Moltrex starts later inherits it


def test_show_requests_from_another_thread_arrive_on_the_qt_thread(
    qtbot: QtBot, controller: AppController
) -> None:
    import threading

    threads: list[threading.Thread] = []
    controller.showRequested.connect(lambda: threads.append(threading.current_thread()))
    with qtbot.waitSignal(controller.showRequested):
        threading.Thread(target=controller.request_show, args=("t",)).start()  # the socket's
    assert threads == [threading.main_thread()]


def test_each_place_reads_as_a_short_path(
    controller: AppController, isolated_home: Path, tmp_path: Path
) -> None:
    downloads = fmt.folder(isolated_home / "Downloads")
    assert controller.placeText("") == downloads
    assert controller.placeText("disk_images") == fmt.folder(
        isolated_home / "Downloads" / "Disk images"
    )
    picked = QUrl.fromLocalFile(str(isolated_home / "ISOs")).toString()
    assert controller.placeText(picked) == fmt.folder(isolated_home / "ISOs")
    assert controller.placeText(str(tmp_path)) == str(tmp_path)  # outside home: the full path


def test_dropped_links_open_the_add_dialog_once_each(
    qtbot: QtBot, controller: AppController
) -> None:
    """Firefox drags a link as its URL plus the same URL as text: one download, not two."""
    with qtbot.waitSignal(controller.linksDropped) as dropped:
        controller.drop(["https://a.test/x.iso"], "look: https://a.test/x.iso, https://b.test/y")
    assert args(dropped) == ["https://a.test/x.iso\nhttps://b.test/y"]  # only the links
    with qtbot.waitSignal(controller.linksDropped) as dropped:
        controller.drop(["https://a.test/only-a-url"], "")  # some apps send no text
    assert args(dropped) == ["https://a.test/only-a-url"]


@pytest.mark.parametrize(
    ("urls", "text", "words"),
    [
        (["file:///home/me/x.iso"], "", "already on your computer"),
        ([], "just some words", "no link in what you dropped"),
        ([], "", "no link in what you dropped"),
    ],
)
def test_a_drop_without_links_says_why_nothing_happened(
    qtbot: QtBot, controller: AppController, urls: list[str], text: str, words: str
) -> None:
    dropped: list[str] = []
    controller.linksDropped.connect(dropped.append)
    with qtbot.waitSignal(controller.notice) as notice:
        controller.drop(urls, text)
    assert words in args(notice)[0]
    assert dropped == []


def test_the_sidebar_categories_change_only_when_their_counts_do(
    qtbot: QtBot, controller: AppController, model: JobListModel
) -> None:
    assert controller.property("categoryCounts") == []
    iso = Job.create("https://a.test/x.iso", now=1.0)
    with qtbot.waitSignal(controller.categoriesChanged):
        model.apply(1, JobAdded(replace(iso, state=JobState.RUNNING, size_total=10 * MB)))
    model.apply(2, JobAdded(Job.create("https://a.test/y.mp4", now=2.0)))
    assert controller.property("categoryCounts") == [
        {"key": "videos", "label": "Videos", "count": 1},
        {"key": "disk_images", "label": "Disk images", "count": 1},
    ]  # in the sidebar's order, not the order they arrived
    with qtbot.assertNotEmitted(controller.categoriesChanged):  # progress: the same counts
        model.apply_progress([(3, JobProgress(iso.id, MB, 10 * MB, 1000.0))])
        model.apply(4, JobChanged(replace(iso, state=JobState.PAUSED)))


def test_the_users_organise_lists_reach_the_categories(
    qtbot: QtBot, controller: AppController, model: JobListModel
) -> None:
    model.apply(1, JobAdded(Job.create("https://a.test/notes.txt", now=1.0)))
    changes = {"organise": {"documents": "pdf", "programs": "txt"}}
    with qtbot.waitSignal(controller.categoriesChanged):
        controller.use_settings(with_changes(Settings(), changes))
    assert controller.property("categoryCounts") == [
        {"key": "programs", "label": "Programs", "count": 1}
    ]


def test_clear_history_says_what_it_did(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    commands.result = 3
    with qtbot.waitSignal(controller.notice) as notice:
        controller.clearHistory(True)
    assert args(notice) == [
        "Cleared 3 finished downloads from the history and moved the files to the Trash."
    ]
    assert commands.calls[-1] == ("clear_finished", ())
    assert commands.options[-1] == {"trash_files": True}
    commands.result = 1
    with qtbot.waitSignal(controller.notice) as notice:
        controller.clearHistory(False)
    assert args(notice) == ["Cleared 1 finished download from the history."]
    commands.result = 0
    with qtbot.waitSignal(controller.notice) as notice:
        controller.clearHistory(True)  # nothing was there: no claim about the Trash
    assert args(notice) == ["Cleared 0 finished downloads from the history."]


def test_a_trashed_file_is_named_in_its_toast(
    qtbot: QtBot, controller: AppController, commands: FakeCommands, model: JobListModel
) -> None:
    job = replace(Job.create("https://a.test/x", now=1.0), filename="holiday.mp4")
    model.apply(1, JobAdded(job))
    with qtbot.waitSignal(controller.notice) as notice:
        controller.trashFile(job.id)
    assert args(notice) == ["holiday.mp4 is in the Trash now."]
    assert commands.calls[-1] == ("remove", (job.id,))
    assert commands.options[-1] == {"trash_file": True}
    with qtbot.waitSignal(controller.notice) as notice:
        controller.trashFile("gone")  # left the list meanwhile
    assert args(notice) == ["The file is in the Trash now."]


def test_a_refused_trash_says_so(
    qtbot: QtBot, controller: AppController, commands: FakeCommands
) -> None:
    commands.fail["clear_finished"] = TrashError(2)
    with qtbot.waitSignal(controller.notice) as notice:
        controller.clearHistory(True)
    assert "couldn't move 2 files to the Trash" in args(notice)[0]


# --- the Settings page (D46) and start on login (D45) ------------------------------------------


def test_one_option_at_a_time_is_checked_then_sent(
    controller: AppController, commands: FakeCommands
) -> None:
    assert controller.setSetting("downloads", "max_simultaneous", 5.0) == ""  # QML's float
    assert commands.calls == [("update_settings", ({"downloads": {"max_simultaneous": 5}},))]
    sent = cast(dict[str, dict[str, object]], commands.calls[0][1][0])
    assert type(sent["downloads"]["max_simultaneous"]) is int
    assert controller.setSetting("app", "theme", "light") == ""
    assert commands.calls[-1] == ("update_settings", ({"app": {"theme": "light"}},))


@pytest.mark.parametrize(
    ("section", "key", "value", "why"),
    [
        ("downloads", "max_simultaneous", 0, "Must be between 1 and 20."),
        ("downloads", "max_simultaneous", 2.5, "Must be a whole number."),
        ("downloads", "organise", "yes", "Must be true or false."),
        ("app", "close", "sometimes", "Must be one of: ask, tray, quit."),
        ("proxy", "url", "ftp://p", "Must start with one of: http://, https://, socks5://, "
         "socks5h://, socks4://."),
        ("downloads", "nope", 1, "Moltrex doesn't know that setting."),
        ("nope", "nope", 1, "Moltrex doesn't know that setting."),
    ],
)  # fmt: skip
def test_a_bad_value_says_why_and_sends_nothing(
    controller: AppController, commands: FakeCommands, section: str, key: str, value: object,
    why: str,
) -> None:  # fmt: skip
    assert controller.setSetting(section, key, value) == why
    assert commands.calls == []


def test_the_page_reads_values_defaults_and_bounds_from_the_core(
    controller: AppController,
) -> None:
    assert controller.property("settingsValues")["downloads"]["max_simultaneous"] == 3
    changed = with_changes(Settings(), {"downloads": {"max_simultaneous": 7}})
    controller.use_settings(with_changes(changed, {"app": {"theme": "dark"}}))
    assert controller.property("settingsValues")["downloads"]["max_simultaneous"] == 7
    assert controller.property("settingsDefaults")["downloads"]["max_simultaneous"] == 3
    rule = controller.property("settingRules")["downloads"]["max_simultaneous"]
    assert (rule["kind"], rule["lo"], rule["hi"]) == ("int", 1, 20)
    assert controller.property("settingRules")["app"]["close"]["choices"] == ["ask", "tray", "quit"]
    assert controller.property("themeMode") == "dark"


def test_the_download_folder_comes_from_the_folder_dialog(
    controller: AppController, commands: FakeCommands, tmp_path: Path
) -> None:
    assert controller.setDownloadFolder(QUrl.fromLocalFile(str(tmp_path)).toString()) == ""
    assert commands.calls[-1] == ("update_settings", ({"downloads": {"folder": str(tmp_path)}},))
    assert controller.setDownloadFolder("") == ""  # back to the system's Downloads folder
    assert commands.calls[-1] == ("update_settings", ({"downloads": {"folder": ""}},))


def test_start_on_login_switches_the_desktop_entry(
    qtbot: QtBot, controller: AppController, isolated_home: Path
) -> None:
    entry = Path(os.environ["XDG_CONFIG_HOME"]) / "autostart" / "moltrex.desktop"
    assert controller.property("autostartOn") is False
    with qtbot.waitSignal(controller.autostartChanged):
        controller.setAutostart(True)
    assert entry.exists() and controller.property("autostartOn") is (sys.platform == "linux")
    entry.unlink()  # switched off in System Settings while Moltrex ran
    with qtbot.waitSignal(controller.autostartChanged):
        controller.refreshAutostart()
    assert controller.property("autostartOn") is False
    controller.setAutostart(True)
    with qtbot.waitSignal(controller.autostartChanged):
        controller.setAutostart(False)
    assert not entry.exists()


def test_a_login_start_that_cant_be_written_says_so(
    qtbot: QtBot, controller: AppController, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_command: object) -> None:
        raise PermissionError("read-only home")

    monkeypatch.setattr("moltrex.platform.autostart.enable", refuse)
    with qtbot.waitSignal(controller.notice) as notice:
        controller.setAutostart(True)
    assert args(notice) == ["Moltrex couldn't change what starts when you log in."]


def test_the_troubleshooting_folders(controller: AppController, isolated_home: Path) -> None:
    del isolated_home
    config = QUrl(controller.property("configFolderUrl")).toLocalFile()
    logs = QUrl(controller.property("logFolderUrl")).toLocalFile()
    assert Path(config) == paths.config_dir()
    assert Path(logs) == paths.log_dir()


# --- the desktop's proxy, in Settings (D49) --------------------------------------------------


@pytest.mark.parametrize(
    ("found", "said"),
    [
        (SystemProxy(), "Your desktop uses no proxy."),
        (SystemProxy(https="http://env:3128"), "Your desktop's proxy is http://env:3128."),
        (
            SystemProxy(script=True),
            "Your desktop uses a proxy script, which Moltrex can't read, so “Same as the "
            "desktop” connects directly.",
        ),
        (  # the script is ignored, so the environment's proxy is what's used
            SystemProxy(http="http://env:3128", script=True),
            "Your desktop's proxy is http://env:3128.",
        ),
    ],
)
def test_the_desktops_proxy_in_one_sentence(found: SystemProxy, said: str) -> None:
    assert describe_proxy(found) == said


def test_settings_never_show_the_proxy_password() -> None:
    said = describe_proxy(SystemProxy(https="http://bob:hunter2@p:3128"))
    assert "hunter2" not in said and "p:3128" in said
