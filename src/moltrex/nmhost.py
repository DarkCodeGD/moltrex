# SPDX-License-Identifier: GPL-3.0-or-later
"""`moltrex-nmhost`: the native-messaging host (D6, D59; docs/PROTOCOL.md, "The host stub").

The browser starts one of these for each port its extension opens, and stops it when the port
closes. It relays frames between the browser (stdin/stdout) and the running Moltrex's local
socket (D35), both ways, on two threads:

    browser ──stdin──► [frame ok? envelope ok?] ──► socket ──► Moltrex
    browser ◄─stdout── [frame ok? envelope ok?] ◄── socket ◄── Moltrex

It reads no further than the envelope: the app is the one place that checks a message (D59).
Its own jobs are the ones only it can do:

- **Check the caller.** Only Moltrex's own extensions get through, a second lock behind the
  native-messaging manifest's allow-list.
- **Start Moltrex** when the first message, `hello`, says the extension needs it (`start`),
  and wait up to 10 s for its socket. Without `start` it answers `not_running`.
- **Keep stdout clean.** stdout *is* the protocol: anything else printed there would break the
  framing, so `sys.stdout` points at stderr from the first line, and log lines go to a file
  of the host's own (never message bodies: golden rule 4).

It exits when either side closes, so the other side sees the session end. A separate entry point
from `moltrex` on purpose: it starts in a fraction of the app's time and never loads Qt.
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import BinaryIO, NoReturn

from moltrex.ipc import protocol
from moltrex.ipc.framing import ProtocolError, decode, frame, read_frame, write_message
from moltrex.ipc.server import SUPPORTED, socket_path
from moltrex.platform.native_messaging import Identity

log = logging.getLogger(__name__)

#: The name the native-messaging manifests register (reverse-DNS, lower case, as browsers want).
MANIFEST_NAME = "io.github.darkcodegd.moltrex"
#: The Firefox extension's Gecko id. Fixed for good: AMO and every manifest refer to it.
FIREFOX_EXTENSION_ID = "moltrex@darkcodegd.github.io"
#: Chromium extension ids. The first comes from the public key pinned as the extension
#: manifest's `key` (`extension/chromium-dev-key.txt`, D18), so unpacked builds keep it on every
#: machine. The Chrome Web Store's own id joins in Phase 10.
CHROMIUM_EXTENSION_IDS = frozenset({"bphpahopimfacbhifdijipgaecfbohae"})
#: What the native-messaging manifests register (D60).
IDENTITY = Identity(MANIFEST_NAME, FIREFOX_EXTENSION_ID, CHROMIUM_EXTENSION_IDS)
LOG_FILE_NAME = "nmhost.log"
START_WAIT = 10.0  # seconds to wait for a Moltrex the host started (cold start, slow disk)
POLL = 0.1


def caller_allowed(
    argv: Sequence[str],
    *,
    firefox: str = FIREFOX_EXTENSION_ID,
    chromium: frozenset[str] | None = None,
) -> bool:
    """Is the browser starting us for one of Moltrex's extensions? Firefox passes the
    manifest's path and the extension's id; Chromium browsers pass `chrome-extension://<id>/`
    (and on Windows a `--parent-window=` handle after it)."""
    chromium = CHROMIUM_EXTENSION_IDS if chromium is None else chromium
    args = [a for a in argv if not a.startswith("--parent-window=")]
    if len(args) == 2 and args[1] == firefox:
        return True
    if len(args) == 1 and args[0].startswith("chrome-extension://"):
        return args[0].removeprefix("chrome-extension://").rstrip("/") in chromium
    return False


def launch_moltrex() -> None:
    """Start Moltrex in the tray, detached, so it outlives this host and the browser's port.
    Through this interpreter, so it's the Moltrex this host came with, whatever PATH says."""
    subprocess.Popen(  # a fixed command: this interpreter, our own module
        [sys.executable, "-m", "moltrex", "--background"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # not in the browser's process group: closing a tab won't kill it
        close_fds=True,
    )


class Host:
    """One relay between one browser port and Moltrex."""

    def __init__(
        self,
        browser_in: BinaryIO,
        browser_out: BinaryIO,
        *,
        runtime: Path,
        launch: Callable[[], None] = launch_moltrex,
        start_wait: float = START_WAIT,
        allowed: Callable[[Sequence[str]], bool] = caller_allowed,
    ) -> None:
        self._in = browser_in
        self._out = browser_out
        self._out_lock = threading.Lock()  # both relay threads may write to the browser
        self._runtime = runtime
        self._launch = launch
        self._start_wait = start_wait
        self._allowed = allowed

    def run(self, argv: Sequence[str]) -> int:
        """Relay until either side closes. Returns the process's exit code."""
        if not self._allowed(argv):
            log.warning("refused a caller that isn't one of Moltrex's extensions")
            self._tell(
                protocol.error("This host only talks to Moltrex's extensions.", code="unreachable")
            )
            return 1
        try:
            first = read_frame(self._in.read)
            if first is None:
                return 0  # the port closed before saying anything
            hello = decode(first)
            head = protocol.envelope(hello)
        except ProtocolError as exc:
            self._tell(protocol.error_for(exc))
            return 1
        if head.type != "hello":
            self._tell(protocol.error('A session starts with "hello".', re=head.id))
            return 1
        sock = self._connect(start=hello.get("start") is True, re=head.id)
        if sock is None:
            return 0
        with sock:
            try:
                sock.sendall(frame(first))
            except OSError:
                self._tell(
                    protocol.error("Moltrex closed the connection.", code="unreachable", re=head.id)
                )
                return 0
            upstream = threading.Thread(
                target=self._browser_to_app, args=(sock,), name="nmhost-up", daemon=True
            )
            upstream.start()
            self._app_to_browser(sock)
        return 0

    # --- connecting ---------------------------------------------------------------------------

    def _connect(self, *, start: bool, re: int | None) -> socket.socket | None:
        sock = self._try_connect()
        if sock is not None:
            return sock
        if not start:
            self._tell(protocol.error("Moltrex isn't running.", code="not_running", re=re))
            return None
        log.info("starting Moltrex for the browser")
        try:
            self._launch()
        except OSError:
            log.exception("couldn't start Moltrex")
        deadline = time.monotonic() + self._start_wait
        while time.monotonic() < deadline:
            time.sleep(POLL)
            sock = self._try_connect()
            if sock is not None:
                return sock
        self._tell(
            protocol.error(
                "Moltrex didn't start in time. Try opening it from the app menu.",
                code="unreachable",
                re=re,
            )
        )
        return None

    def _try_connect(self) -> socket.socket | None:
        if not SUPPORTED:
            return None
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(str(socket_path(self._runtime)))
        except OSError:
            sock.close()
            return None
        return sock

    # --- relaying ------------------------------------------------------------------------------

    def _browser_to_app(self, sock: socket.socket) -> None:
        """Browser -> Moltrex. When the browser closes the port, close the socket for writing:
        Moltrex ends the session, and `_app_to_browser` sees it end."""
        try:
            while True:
                try:
                    body = read_frame(self._in.read)
                except ProtocolError as exc:
                    self._tell(protocol.error_for(exc))  # a broken frame: nothing after it is safe
                    return
                if body is None:
                    return
                try:
                    protocol.envelope(decode(body))
                except ProtocolError as exc:
                    self._tell(protocol.error_for(exc))  # refused here; the session goes on
                    continue
                sock.sendall(frame(body))
        except OSError:
            return  # Moltrex went away; `_app_to_browser` is ending too
        finally:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def _app_to_browser(self, sock: socket.socket) -> None:
        """Moltrex -> browser, until Moltrex closes the session (or quits)."""
        while True:
            try:
                body = read_frame(sock.recv)
            except (ProtocolError, OSError):
                log.warning("the connection to Moltrex broke")
                return
            if body is None:
                return
            try:
                protocol.envelope(decode(body))
            except ProtocolError:
                log.warning("dropped a malformed message from Moltrex")
                continue
            with self._out_lock:
                try:
                    self._out.write(frame(body))
                    self._out.flush()
                except OSError:
                    return  # the browser is gone

    def _tell(self, message: dict[str, object]) -> None:
        """A message from the host itself to the browser."""
        with self._out_lock, contextlib.suppress(OSError, ProtocolError):
            write_message(self._out, message)


def main(argv: Sequence[str] | None = None) -> NoReturn:
    """The console script. The browser gives the caller as arguments; stdin and stdout are the
    port. It ends with `os._exit`: the relay thread may still be blocked reading stdin, and a
    normal interpreter shutdown can abort on that thread's lock on the stream ("could not
    acquire lock ... at interpreter shutdown")."""
    browser_in, browser_out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # stdout is the protocol: a stray print must never land on it

    from moltrex.logsetup import configure_logging, debug_requested
    from moltrex.platform import paths

    configure_logging(
        paths.log_dir(), debug=debug_requested(), console=False, file_name=LOG_FILE_NAME
    )
    host = Host(browser_in, browser_out, runtime=paths.runtime_dir())
    code = host.run(sys.argv[1:] if argv is None else argv)
    with contextlib.suppress(OSError):
        browser_out.flush()
    logging.shutdown()
    os._exit(code)


if __name__ == "__main__":
    main()
