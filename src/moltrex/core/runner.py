# SPDX-License-Identifier: GPL-3.0-or-later
"""`CoreRunner`: the core's own thread and event loop, plus a thread-safe door into it (D2).

Picture the core as a workshop with one craftsman (the asyncio loop) who never leaves it. Other
threads (the Qt UI, the IPC server) can't walk in and use the tools; they pass a work order
through the hatch and get a ticket back:

    runner = CoreRunner(lambda: CoreAPI.open(...))
    runner.start()                                   # blocks until the queue is loaded
    job = runner.call(CoreAPI.add, url).result()     # any thread; a concurrent Future
    runner.stop()                                    # checkpoints downloads, flushes the store

`call()` is generic over CoreAPI's methods, so every command gets the same typed door, with no
wrapper per method to keep in sync. Events don't need the hatch: `runner.api.subscribe()` is
thread-safe, and callbacks run on the core thread (the Qt bridge re-emits them as queued signals).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import Future
from typing import Any, Concatenate

from moltrex.core.api import CoreAPI

log = logging.getLogger(__name__)


class CoreNotRunningError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Moltrex's download engine isn't running.")


class CoreRunner:
    def __init__(self, factory: Callable[[], Awaitable[CoreAPI]]) -> None:
        self._factory = factory
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._api: CoreAPI | None = None
        self._stopped = asyncio.Event()  # bound lazily to the core loop on first use

    @property
    def api(self) -> CoreAPI:
        """The live API, for `subscribe()`. Don't await its methods from other threads."""
        if self._api is None:
            raise CoreNotRunningError
        return self._api

    @property
    def running(self) -> bool:
        return self._api is not None

    def start(self, timeout: float = 30.0) -> None:
        """Start the core thread and wait until the queue is loaded. Startup errors (e.g. a
        queue from a newer Moltrex) are raised here, in the caller's thread."""
        if self._thread is not None:
            raise RuntimeError("CoreRunner can only be started once")
        ready: Future[CoreAPI] = Future()
        self._thread = threading.Thread(
            target=self._main, args=(ready,), name="moltrex-core", daemon=True
        )
        self._thread.start()
        try:
            self._api = ready.result(timeout)
        except BaseException:
            self._thread.join(timeout)
            raise

    def call[**P, T](
        self,
        method: Callable[Concatenate[CoreAPI, P], Coroutine[Any, Any, T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Future[T]:
        """Run `CoreAPI.<method>(*args)` on the core loop. Safe from any thread except the
        core thread itself (code there awaits the API directly)."""
        api, loop = self._api, self._loop
        if api is None or loop is None:
            raise CoreNotRunningError
        if threading.current_thread() is self._thread:
            raise RuntimeError("on the core thread, await the CoreAPI method directly")
        return asyncio.run_coroutine_threadsafe(method(api, *args, **kwargs), loop)

    def stop(self, timeout: float = 60.0) -> None:
        """Shut down cleanly: running downloads are checkpointed and requeued, every write is
        flushed, the thread exits. Safe to call twice."""
        loop, thread = self._loop, self._thread
        if self._api is None or loop is None or thread is None:
            return
        self._api = None  # new calls fail fast from here on
        loop.call_soon_threadsafe(self._stopped.set)
        thread.join(timeout)
        if thread.is_alive():
            log.error("the core thread didn't stop within %.0f s", timeout)

    # --- the core thread -------------------------------------------------------------------------

    def _main(self, ready: Future[CoreAPI]) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._serve(ready))
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def _serve(self, ready: Future[CoreAPI]) -> None:
        try:
            api = await self._factory()
        except BaseException as exc:
            ready.set_exception(exc)
            return
        ready.set_result(api)
        await self._stopped.wait()
        try:
            await api.shutdown()
        except Exception:
            log.exception("error while shutting the core down")
