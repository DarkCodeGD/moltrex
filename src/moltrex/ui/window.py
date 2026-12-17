# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop window: wires the bridge, the models and the controller to the QML engine.

`UiSession` is everything except the event loop, so tests can build it, look at it and close
it. `run_window` is what `app.py` calls: it owns `QGuiApplication.exec()` until the window
closes. The order matters, inside-out: bridge first (so no event is missed), then the snapshot
request, then QML (which only ever reads the models).
"""

from __future__ import annotations

import contextlib
import logging
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, QSocketNotifier, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlError
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle

from moltrex.browser.question import Asker
from moltrex.core.api import CoreAPI
from moltrex.core.job import Job
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.platform import motion
from moltrex.platform.sleep import SleepInhibitor
from moltrex.ui import geometry, words
from moltrex.ui.awake import Inhibitor, KeepAwake
from moltrex.ui.bridge import EventBridge
from moltrex.ui.browsers import BrowserCheck, Checker
from moltrex.ui.controller import AppController, LinkOpener
from moltrex.ui.icon import app_icon
from moltrex.ui.logins import Keyring, Logins
from moltrex.ui.models import JobFilter, JobListModel
from moltrex.ui.questions import Questions
from moltrex.ui.theme import QML_IMPORT_NAME as THEME_URI
from moltrex.ui.theme import Theme

log = logging.getLogger(__name__)

QML_DIR = Path(__file__).parent / "qml"

#: How app.py lends the window its "bring yourself forward" hook (D35): called with the hook
#: once the window is up, and with None when it's gone.
ShowHook = Callable[[Callable[[str], None] | None], None]
AskerHook = Callable[[Asker | None], None]


class UiSession:
    def __init__(
        self,
        core: CoreRunner,
        *,
        motion_scale: float = 1.0,
        background: bool = False,
        inhibitor: Inhibitor | None = None,
        keyring: Keyring | None = None,
        tray: bool | None = None,
        size_file: Path | None = None,
        browser_check: Checker | None = None,
        link_opener: LinkOpener | None = None,
        parent: QObject | None = None,
    ) -> None:
        """`tray`: whether there's a tray to wait in (None: ask the desktop; tests say).
        `size_file`: where the window's size is kept between runs (geometry.py).
        `browser_check`: Settings → Browser's connection check (D68); None hides it.
        `link_opener`: how "Get a new link" reaches the extension (D73)."""
        self.bridge = EventBridge(core.api.subscribe, parent=parent)
        self.model = JobListModel(parent)
        self.jobs = JobFilter(self.model, parent)  # the list, filtered by the sidebar and search
        self.selected = JobFilter(self.model, parent, single=True)  # the inspector's one job
        self.controller = AppController(self.model, core.call, parent)
        self.controller.use_link_opener(link_opener)
        self.bridge.arrived.connect(self.model.apply)
        self.bridge.arrived.connect(self.controller.on_event)
        # Sites that want a login (D52). Tests leave the keyring out: never the real wallet.
        self.logins = Logins(self.controller, self.model, keyring, parent)
        self.bridge.arrived.connect(self.logins.on_event)
        # "Download with Moltrex?" (D57): the browser side asks through this, from its thread.
        self.questions = Questions(parent)
        self.browsers = BrowserCheck(browser_check, parent)
        self.controller.settingsChanged.connect(
            lambda: self.questions.use_rules(self.controller.organise_rules())
        )
        self.bridge.progress.connect(self.model.apply_progress)
        self.errors: list[str] = []
        # No sleeping mid-download (D50). Tests leave it out: they mustn't hold the real desktop.
        controller = self.controller
        self.awake = KeepAwake(
            controller.running, controller.keep_awake, inhibitor or _NoInhibitor(), parent=parent
        )
        controller.totalsChanged.connect(self.awake.update)
        controller.settingsChanged.connect(self.awake.update)

        bridge = self.bridge

        async def snapshot(api: CoreAPI) -> tuple[list[Job], int]:
            # On the core thread: list_jobs has no await inside, so no event can slip between
            # the snapshot and the number read right after it.
            return await api.list_jobs(), bridge.last_seq

        self.controller.run_then(snapshot, self._loaded)
        self.controller.run_then(CoreAPI.get_settings, self._settings_loaded)

        if QQuickStyle.name() != "Basic":  # process-wide, and only before Controls first loads
            QQuickStyle.setStyle("Basic")  # our own look, never the platform's (D40, D41)
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(str(QML_DIR))  # our components: `import Moltrex`
        self.engine.warnings.connect(self._qml_warnings)
        self.theme = theme_of(self.engine)
        self.theme.set_motion_scale(motion_scale)
        # The size it had last time. The compositor keeps a window on screen and Main.qml has
        # a minimum size, so a size saved on a bigger monitor needs no fixing here.
        self._size_file = size_file or geometry.default_file()
        self._size = geometry.load(self._size_file)
        self.engine.setInitialProperties(
            {
                "app": self.controller,
                "logins": self.logins,
                "questions": self.questions,
                "browsers": self.browsers,
                "jobs": self.jobs,
                "selected": self.selected,
                "startHidden": background,  # login start: wait in the tray (if there is one)
                "trayOverride": tray,
                "windowWidth": self._size.width,
                "windowHeight": self._size.height,
                "windowMaximized": self._size.maximized,
            }
        )
        # The tray, and the window once it's needed (D55): a login start builds no window.
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Shell.qml")))
        roots = self.engine.rootObjects()
        # Held for the session: a short-lived Python wrapper for the root, dropped, takes the
        # children found through it down with it (PySide's parent bookkeeping).
        self._shell: QObject | None = roots[0] if roots else None
        self._window: QQuickWindow | None = None  # held too, once built (same reason)
        if self._shell is not None:
            self._shell.windowChanged.connect(self._window_built)  # type: ignore[attr-defined]
            self._window_built()  # an ordinary start builds it right away

    # --- the window's size between runs (geometry.py) ---------------------------------------

    def _window_built(self) -> None:
        window = self.window
        if window is None or getattr(self, "_watching", False):
            return
        self._watching = True
        for changed in (window.widthChanged, window.heightChanged, window.windowStateChanged):
            changed.connect(self._remember_size)
        window.visibleChanged.connect(lambda shown: None if shown else self._save_size())

    def _remember_size(self) -> None:
        """Keep the size it has in its normal state. A maximized window is remembered as
        "maximized", with the size it goes back to when it's un-maximized; a minimized or
        full-screen one changes nothing. Called as it changes (so a resize followed by a
        maximize isn't lost) and again just before saving (the platform may not announce
        every change)."""
        window = self.window
        if window is None:
            return
        states = window.windowStates()
        if states & (Qt.WindowState.WindowMinimized | Qt.WindowState.WindowFullScreen):
            return
        if states & Qt.WindowState.WindowMaximized:
            self._size = replace(self._size, maximized=True)
        else:
            self._size = geometry.WindowSize(window.width(), window.height(), maximized=False)

    def _save_size(self) -> None:
        if self.window is not None:
            self._remember_size()
            geometry.save(self._size_file, self._size)

    def _loaded(self, future: Future[tuple[list[Job], int]]) -> None:
        jobs, seq = future.result()
        self.model.load(jobs, seq)
        log.info("Window shows %d download(s).", len(jobs))

    def _settings_loaded(self, future: Future[Settings]) -> None:
        self.controller.use_settings(future.result())

    def _qml_warnings(self, warnings: list[QQmlError]) -> None:
        for warning in warnings:
            self.errors.append(warning.toString())
            log.warning("QML: %s", warning.toString())

    @property
    def ok(self) -> bool:
        return self._shell is not None

    @property
    def shell(self) -> QObject:
        """Shell.qml: the tray, and the window once it's built."""
        if self._shell is None:
            raise RuntimeError("Shell.qml didn't load: " + "; ".join(self.errors))
        return self._shell

    @property
    def window(self) -> QQuickWindow | None:
        """The main window, or None while Moltrex waits in the tray without one (D55)."""
        if self._window is None:
            made = self.shell.property("window")
            self._window = made if isinstance(made, QQuickWindow) else None
        return self._window

    def close(self) -> None:
        """Window first, then what it shows. Deleting the engine now (not later) destroys the
        window while the models and controller it reads from still exist; otherwise its
        bindings would run once more against objects Python has already let go of."""
        self._save_size()
        self.bridge.close()
        self.awake.close()
        self.logins.close()
        self.questions.close()  # any browser download still waiting goes on in the browser
        self.controller.stop()
        shiboken6.delete(self.engine)


def run_window(
    core: CoreRunner,
    on_show: ShowHook,
    *,
    background: bool = False,
    on_asker: AskerHook | None = None,
    browser_check: Checker | None = None,
    link_opener: LinkOpener | None = None,
) -> int:
    """Show the window (or, with `background`, only the tray icon) and run Qt's event loop
    until Moltrex quits. Returns the exit code. `on_asker` gets the question window to ask the
    browser's questions through while it's up (D57), and None as it goes. `browser_check` is
    Settings → Browser's connection check (D68), `link_opener` how "Get a new link" reaches the
    extension (D73)."""
    existing = QGuiApplication.instance()
    app = existing if isinstance(existing, QGuiApplication) else QGuiApplication(sys.argv[:1])
    app.setApplicationName("moltrex")
    app.setApplicationDisplayName("Moltrex")
    app.setDesktopFileName("moltrex")
    app.setWindowIcon(app_icon())
    # The window may hide in the tray (D44): Moltrex quits when asked to (Main.qml's closing
    # handler, the tray's Quit, a signal), never just because no window is showing.
    app.setQuitOnLastWindowClosed(False)
    words.install(app)  # before any QML or text is made: bindings translate as they're built
    scale = motion.animation_scale()
    log.info("Animation speed factor from the desktop: %g", scale)
    session = UiSession(
        core,
        motion_scale=scale,
        background=background,
        inhibitor=SleepInhibitor(),
        browser_check=browser_check,
        link_opener=link_opener,
    )
    if not session.ok:
        log.error("The window couldn't be built: %s", "; ".join(session.errors) or "unknown")
        session.close()
        return 1
    on_show(session.controller.request_show)
    if on_asker is not None:
        on_asker(session.questions)
    try:
        with quit_on_signals(app):
            return app.exec()
    finally:
        on_show(None)
        if on_asker is not None:
            on_asker(None)  # later catches go straight back to the browser...
        session.close()  # ...and this answers the ones still waiting the same way


class _NoInhibitor:
    def hold(self, reason: str) -> bool:
        del reason
        return False

    def release(self) -> None:
        pass


def theme_of(engine: QQmlApplicationEngine) -> Theme:
    """This engine's `Theme` singleton (made on first use, one per engine)."""
    theme = engine.singletonInstance(THEME_URI, "Theme")
    if not isinstance(theme, Theme):
        raise TypeError(f"the Theme singleton is a {type(theme).__name__}")
    return theme


@contextlib.contextmanager
def quit_on_signals(app: QGuiApplication) -> Iterator[None]:
    """SIGTERM (logging out, `kill`) and SIGINT (Ctrl+C in a terminal) close Moltrex the clean
    way: downloads checkpointed, the queue flushed.

    Python runs its signal handlers between bytecodes, but while Qt's loop waits for events no
    Python runs at all, so a signal would wait for the next mouse move. `set_wakeup_fd` makes
    Python also write a byte to a socket when a signal lands; Qt watches that socket and wakes
    up, and the handler runs at once. A doorbell instead of checking the door every 100 ms.
    Must be entered on the main thread.
    """
    reader, writer = socket.socketpair()
    reader.setblocking(False)
    writer.setblocking(False)
    notifier = QSocketNotifier(reader.fileno(), QSocketNotifier.Type.Read)

    def drain() -> None:
        with contextlib.suppress(OSError):
            reader.recv(64)

    def stop(signum: int, _frame: object) -> None:
        log.info("Got %s: closing.", signal.Signals(signum).name)
        app.quit()

    notifier.activated.connect(drain)
    old_fd = signal.set_wakeup_fd(writer.fileno())
    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
        signal.set_wakeup_fd(old_fd)
        notifier.setEnabled(False)
        reader.close()
        writer.close()
