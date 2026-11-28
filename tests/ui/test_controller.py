# SPDX-License-Identifier: GPL-3.0-or-later
"""The controller: QML's one door to the core (D40, golden rules 2 and 6)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import Future
from dataclasses import replace
from typing import Any, Concatenate, cast

import pytest
from pytestqt.qtbot import QtBot

from moltrex.core.api import CoreAPI
from moltrex.core.errors import CoreError
from moltrex.core.events import JobProgress, LoginNeeded
from moltrex.core.job import Job, JobState
from moltrex.core.runner import CoreNotRunningError
from moltrex.ui.controller import HISTORY_SECONDS, AppController
from moltrex.ui.models import JobListModel
from tests.ui.qt import args

MB = 1024**2


class FakeCommands:
    """Stands in for `CoreRunner.call`: records each command and answers it at once, from
    another thread when asked to (like the core does)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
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
        del kwargs
        if self.stopped:
            raise CoreNotRunningError
        self.calls.append((method.__name__, args))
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


def test_pasted_links_are_queued_one_by_one(
    controller: AppController, commands: FakeCommands
) -> None:
    sent = controller.addLinks("  https://a.test/1\nhttps://b.test/2   https://c.test/3 \n")
    assert sent == 3
    assert [args for _, args in commands.calls] == [
        ("https://a.test/1",),
        ("https://b.test/2",),
        ("https://c.test/3",),
    ]
    assert controller.addLinks("   \n") == 0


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


def test_a_login_prompt_reaches_qml(qtbot: QtBot, controller: AppController) -> None:
    with qtbot.waitSignal(controller.loginNeeded) as blocker:
        controller.on_event(1, LoginNeeded("j", "https://a.test", None, rejected=True))
    assert args(blocker) == ["j", "https://a.test", "", True]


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
