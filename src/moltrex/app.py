# SPDX-License-Identifier: GPL-3.0-or-later
"""Composition root: the one place allowed to import every layer and wire them together.

Think of it as the switchboard. The core only knows the `Downloader` and `Store` interfaces;
this module plugs the real backends, the SQLite store, the IPC server and the Qt UI into
those sockets at startup. Keeping all the wiring here is what lets import-linter keep every
other package honest (golden rules 1, 2 and 8).

So far it wires logging, settings, the HTTP engine, the core (SQLite queue + settings file)
the local socket with its single-instance lock (D35), and the Qt Quick window (D40), which is
imported only when there is a window to show, so `--version` and a forwarding launch never load Qt.
The UI arrives in Phase 2. Until then `run()` starts the engine, reports the queue and stops it
cleanly, which proves the wiring end to end.
"""

from __future__ import annotations

import functools
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from typing import Protocol

from moltrex import __version__
from moltrex.backends.http import HttpDownloader
from moltrex.browser import reach
from moltrex.browser.question import Asker, AskRelay
from moltrex.browser.reach import Reach
from moltrex.browser.side import BrowserSide
from moltrex.core.api import CoreAPI
from moltrex.core.downloader import Downloader
from moltrex.core.errors import CoreError
from moltrex.core.job import Job
from moltrex.core.limits import HostLimiter
from moltrex.core.runner import CoreRunner
from moltrex.core.settings import Settings
from moltrex.core.store import StoreError
from moltrex.ipc import client, protocol
from moltrex.ipc.framing import ProtocolError
from moltrex.ipc.server import SUPPORTED, Browser, Handlers, LocalServer, Opened
from moltrex.logsetup import configure_logging, debug_requested
from moltrex.platform import instance, paths, proxy
from moltrex.platform.instance import ACTIVATION_TOKEN
from moltrex.store.settings_file import SETTINGS_FILE_NAME, SettingsFile
from moltrex.store.sqlite import QUEUE_FILE_NAME, SqliteJobStore

log = logging.getLogger(__name__)


class WindowRunner(Protocol):
    """Runs the window until it closes and returns the exit code. While it's up it lends out
    (then takes back, with None) two things: its "come forward" hook (D35), which takes the
    Wayland activation token a second launch passed on ("" when there was none), and the
    question window the browser's catches are asked through (D57). It's given Settings →
    Browser's connection check (D68) and the way to ask an extension for a new link (D73), or
    None for both where browsers can't reach Moltrex."""

    def __call__(
        self,
        core: CoreRunner,
        on_show: Callable[[Callable[[str], None] | None], None],
        /,
        *,
        on_asker: Callable[[Asker | None], None],
        browser_check: Callable[[], list[Reach] | None] | None,
        link_opener: Callable[[Job], Future[bool]] | None,
    ) -> int: ...


def run(
    *,
    debug: bool = False,
    urls: Sequence[str] = (),
    background: bool = False,
    window: WindowRunner | None = None,
) -> int:
    """Start Moltrex, or hand `urls` to the Moltrex that's already running. Returns the
    process exit code. `background` (a login start) waits in the tray instead of opening the
    window. `window` replaces the real one (tests)."""
    debug = debug or debug_requested()
    log_dir = paths.log_dir()
    log_file = configure_logging(log_dir, debug=debug)

    lock = instance.acquire(paths.runtime_dir())
    if lock is None:  # another Moltrex has this session: pass the request on and leave
        return forward(urls, background=background)
    try:
        return _run_primary(log_file, debug=debug, urls=urls, background=background, window=window)
    finally:
        lock.release()


def _run_primary(
    log_file: object,
    *,
    debug: bool,
    urls: Sequence[str],
    background: bool,
    window: WindowRunner | None,
) -> int:
    log_dir = paths.log_dir()
    log.info("Moltrex %s starting (log: %s)", __version__, log_file)

    settings_file = SettingsFile(paths.config_dir() / SETTINGS_FILE_NAME)
    settings, problems = settings_file.load()
    for problem in problems:
        log.warning("Settings: %s", problem)
    if not settings_file.path.exists():
        settings_file.save(settings)  # first run: a commented file people can find and edit
        log.info("Wrote default settings to %s", settings_file.path)
    if settings.advanced.debug_logging and not debug:
        configure_logging(log_dir, debug=True)
        log.debug("Debug logging enabled from settings")

    core = open_core(settings_file, settings)
    try:
        core.start()
    except StoreError as exc:
        log.error("%s", exc)
        return 1
    show = ShowRelay()
    asks = AskRelay(starting=True)  # the window lends it the question window (D57, D76)
    browser = BrowserSide(core, asker=asks) if SUPPORTED else None
    server = serve_local(core, show=show, browser=browser)
    threading.Thread(target=set_up_browsers, name="moltrex-browsers", daemon=True).start()
    try:
        if urls:
            opened = add_urls(core, tuple(urls))
            for url, why in opened.failed:
                _say(f"{url}: {why}")
        if window is None:
            # Here, not at the top: `--version` and a forwarding launch never load Qt.
            from moltrex.ui.window import run_window

            window = functools.partial(run_window, background=background)
        return window(
            core,
            show.set,
            on_asker=asks.set,
            browser_check=browser_check(browser),
            link_opener=browser.new_link if browser is not None else None,
        )
    finally:
        asks.set(None)  # the window may never have come up: nobody will answer now
        if server is not None:
            server.close()  # ends every browser session first
        if browser is not None:
            browser.stop()
        core.stop()
        log.info("Moltrex stopped.")


def set_up_browsers() -> None:
    """Point every browser that has run on this account at `moltrex-nmhost` (D60). At every
    start, so a browser installed since, or a moved Moltrex, is picked up; off the main
    thread, so a slow home folder never delays the window."""
    from moltrex.nmhost import IDENTITY
    from moltrex.platform import native_messaging

    try:
        host = native_messaging.host_executable()
        if host is None:
            log.warning("moltrex-nmhost isn't installed with Moltrex: browsers can't reach it")
            return
        statuses = native_messaging.install(IDENTITY, host)
        ready = native_messaging.names(statuses, native_messaging.State.READY)
        log.info("Browsers that can reach Moltrex: %s", ", ".join(ready) or "none found")
    except Exception:
        log.exception("Setting up the browsers failed")


def browser_check(side: BrowserSide | None) -> Callable[[], list[Reach] | None] | None:
    """Settings → Browser's "Check browser connection" (D68): set every browser up again where
    it isn't, and say which extensions are talking to Moltrex now. None where browsers can't
    reach Moltrex at all (no native messaging here)."""
    if side is None:
        return None

    def check() -> list[Reach] | None:
        from moltrex.nmhost import IDENTITY
        from moltrex.platform import native_messaging

        host = native_messaging.host_executable()
        if host is None:
            return None
        return reach.check(IDENTITY, host, side.open_families())

    return check


class ShowRelay:
    """Brings the window forward when asked, from the local socket's threads (D35). Before the
    window is up (or after it's gone) a request is just logged."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._target: Callable[[str], None] | None = None

    def set(self, target: Callable[[str], None] | None) -> None:
        with self._lock:
            self._target = target

    def __call__(self, activation_token: str = "") -> None:
        with self._lock:
            target = self._target
        if target is None:
            log.info("Asked to show the window before it's up.")
        else:
            target(activation_token)


# --- the local socket and single instance (D35) ---------------------------------------------------


def serve_local(
    core: CoreRunner, *, show: Callable[[str], None], browser: Browser | None = None
) -> LocalServer | None:
    """Start the local socket for `core` (the caller holds the instance lock), serving browser
    sessions through `browser` (D59). If it can't start, Moltrex still runs: only second
    launches and the browser extension can't reach it."""
    if not SUPPORTED:
        log.info("No local socket on this system yet: second launches start their own window.")
        return None
    handlers = Handlers(
        add=lambda urls: add_urls(core, urls), show=show, version=__version__, browser=browser
    )
    server = LocalServer(paths.runtime_dir(), handlers)
    try:
        server.start()
    except OSError as exc:
        log.warning("Second launches can't reach this Moltrex: %s", exc)
        return None
    return server


def add_urls(core: CoreRunner, urls: tuple[str, ...]) -> Opened:
    """Queue each URL, collecting the plain-language reason for any the core refuses."""
    added: list[str] = []
    failed: list[tuple[str, str]] = []
    for url in urls:
        try:
            added.append(core.call(CoreAPI.add, url).result(timeout=30).id)
        except CoreError as exc:
            failed.append((url, str(exc)))
    return Opened(added=added, failed=failed)


def forward(urls: Sequence[str], *, wait: float = 5.0, background: bool = False) -> int:
    """Hand `urls` (or, with none, "show yourself") to the running Moltrex. It may still be
    starting, so a missing socket is retried for up to `wait` seconds. A `background` launch
    with no URLs only checks Moltrex is there: two browsers' hosts may start Moltrex at the same
    moment (docs/PROTOCOL.md), and the one that loses the lock mustn't pop the window up."""
    message: dict[str, object]
    if urls:
        message = {"v": protocol.VERSION, "type": "open", "urls": list(urls)}
    elif background:
        message = {"v": protocol.VERSION, "type": "ping"}
    else:
        message = {"v": protocol.VERSION, "type": "show"}
        token = os.environ.get(ACTIVATION_TOKEN, "")
        if protocol.valid_token(token):  # lets Wayland give the running window the focus
            message["activation_token"] = token
    deadline = time.monotonic() + wait
    while True:
        try:
            reply = client.request(paths.runtime_dir(), message)
            break
        except (OSError, ProtocolError) as exc:
            if time.monotonic() >= deadline:
                log.error("Moltrex is already running but didn't answer: %s", exc)
                _say("Moltrex is already running but didn't answer.")
                return 1
            time.sleep(0.1)
    if reply.get("type") == "error":
        _say(str(reply.get("message")))
        return 1
    for failure in reply.get("failed") or []:
        _say(f"{failure.get('url')}: {failure.get('message')}")
    log.info("Handed %d link(s) to the running Moltrex.", len(urls))
    return 0 if not reply.get("failed") else 1


def default_backends(limiter: HostLimiter) -> list[Downloader]:
    """The download backends, in priority order (yt-dlp, gallery-dl and torrents come later)."""
    # "Same as the desktop" asks the desktop's proxy setting, per download address (D49)
    return [HttpDownloader(limiter=limiter, system_proxy=proxy.proxy_for)]


def open_core(
    settings_file: SettingsFile,
    settings: Settings,
    *,
    backends: Sequence[Downloader] | None = None,
) -> CoreRunner:
    """Wire the real core: SQLite queue in the data dir, settings saved to `settings_file`,
    downloads into the system Downloads folder unless the settings say otherwise."""

    async def factory() -> CoreAPI:
        from moltrex.platform.trash import move_to_trash  # loads QtCore: only when serving

        # opened on the core thread, inside the factory, so a slow disk never blocks the caller
        store, problems = SqliteJobStore.open(paths.data_dir() / QUEUE_FILE_NAME)
        for problem in problems:
            log.warning("Queue: %s", problem)
        limiter = HostLimiter(settings.connections.per_host)  # shared: core + every backend
        return await CoreAPI.open(
            store=store,
            backends=default_backends(limiter) if backends is None else backends,
            settings=settings,
            save_settings=settings_file.save,
            system_downloads=paths.downloads_dir(),
            limiter=limiter,
            trash=move_to_trash,
        )

    return CoreRunner(factory)


def _say(text: str) -> None:
    """A line for the person who ran `moltrex` in a terminal (the log has the rest)."""
    sys.stderr.write(f"Moltrex: {text}\n")
