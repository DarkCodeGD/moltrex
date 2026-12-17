# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end, with real browsers: a logged-in download survives a restart (Phase 3's "Done
when"). Nothing is mocked:

    the browser logs in and clicks ──► the extension catches it ──► Moltrex downloads
    5 seconds in, Moltrex is ended (as at a logout) or killed (as in a crash), and the
    browser is closed
    Moltrex starts again, alone ──► it goes on from where it stopped, with the login it saved

The site serves the file only with the login cookie, so finishing proves the cookie outlived the
restart (D56), and it counts the bytes, so finishing from zero would show.

    uv run python scripts/e2e_restart.py chrome
    uv run python scripts/e2e_restart.py brave
    uv run python scripts/e2e_restart.py firefox

Needs what `e2e_catch.py` needs, and like it isn't part of `check.sh`: ~40 s per browser.
"""

from __future__ import annotations

import http.server
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, suppress
from pathlib import Path
from typing import ClassVar

import e2e_catch as e2e
from e2e_catch import COOKIE, DATA, LAUNCHERS, QUIET, REPO, SIZE, check, running, say

NAME = "Lumen-Members.iso"
#: ~5 s in. Moltrex saves its place every 3 s, so a crash costs at most the last 3 s.
STOP_AFTER = SIZE * 3 // 8


class MembersSite(http.server.BaseHTTPRequestHandler):
    """/start logs in (a cookie on a redirect) and leads to /file, which wants the cookie every
    time and serves ranges."""

    lock: ClassVar[threading.Lock] = threading.Lock()
    served: ClassVar[int] = 0  # bytes sent to ranged requests: Moltrex's
    refused: ClassVar[int] = 0
    starts: ClassVar[list[int]] = []

    @classmethod
    def reset(cls) -> None:
        cls.served = cls.refused = 0
        cls.starts = []

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, code: int, body: bytes = b"", **headers: str) -> None:
        self.send_response(code)
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/wait":
            page = b'<meta http-equiv="refresh" content="6;url=/start">'
            self._send(200, page, Content_Type="text/html")
        elif self.path == "/start":
            self._send(302, Set_Cookie=f"{COOKIE}; Path=/; HttpOnly", Location="/file")
        elif self.path == "/file":
            self._file()
        else:
            self._send(404)

    def _file(self) -> None:
        cls = type(self)
        if COOKIE not in self.headers.get("Cookie", ""):
            cls.refused += 1
            self._send(403, b"log in first")
            return
        asked = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range", ""))
        start = int(asked[1]) if asked else 0
        end = int(asked[2]) + 1 if asked and asked[2] else SIZE
        self.send_response(206 if asked else 200)
        self.send_header("Content-Type", "application/x-iso9660-image")
        self.send_header("Content-Disposition", f'attachment; filename="{NAME}"')
        self.send_header("ETag", '"members-1"')
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start))
        if asked:
            self.send_header("Content-Range", f"bytes {start}-{end - 1}/{SIZE}")
            cls.starts.append(start)
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            for at in range(start, end, 16 * 1024):
                piece = DATA[at : min(at + 16 * 1024, end)]
                self.wfile.write(piece)
                if asked:
                    with cls.lock:
                        cls.served += len(piece)
                time.sleep(0.2)


def saved_cookies(data_home: Path) -> int:
    """How many login cookies Moltrex has on disk, asked the database itself."""
    [queue] = data_home.rglob("queue.db")
    with closing(sqlite3.connect(f"file:{queue}?mode=ro", uri=True)) as db:
        return int(db.execute("SELECT count(*) FROM cookies").fetchone()[0])


def scenario(browser: str, how: str, sig: signal.Signals) -> None:
    say(f"Moltrex {how} 5 seconds in, in {browser}:")
    MembersSite.reset()
    failed_before = len(e2e.FAILED)
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MembersSite)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{site.server_port}"
    with tempfile.TemporaryDirectory(prefix="moltrex-e2e-") as folder:
        root = Path(folder)
        env = e2e.isolated_env(root)
        downloads = Path(env["HOME"]) / "Downloads"
        target = downloads / "Disk images" / NAME
        manifest = e2e.has_run_here(browser, env)
        moltrex = [str(REPO / ".venv" / "bin" / "moltrex"), "--background"]
        with running(moltrex, env=env, **QUIET) as first:
            e2e.wait_for(manifest.exists, "Moltrex writing the browser's manifest")
            with LAUNCHERS[browser](env, root, f"{base}/wait", manifest):
                with suppress(TimeoutError):
                    e2e.wait_for(lambda: MembersSite.served >= STOP_AFTER, "the first part")
                first.send_signal(sig)
                first.wait(timeout=15)
        # The browser is closed too: from here on there's only what Moltrex saved.
        time.sleep(0.5)
        had, starts = MembersSite.served, len(MembersSite.starts)
        check(f"it had {had // 1024} of {SIZE // 1024} KiB, and no finished file",
              0 < had < SIZE and not target.exists())  # fmt: skip
        check("the login is saved with the download (D56)", saved_cookies(root) >= 1)
        with running(moltrex, env=env, **QUIET):
            with suppress(TimeoutError):
                e2e.wait_for(target.exists, "the rest")
            again = MembersSite.served - had
            check("Moltrex, started alone, finished it", target.exists())
            check("…every byte the same", target.exists() and target.read_bytes() == DATA)
            check(f"…fetching only the rest ({again // 1024} KiB)",
                  len(MembersSite.starts) > starts and 0 < again < SIZE - had // 4)  # fmt: skip
            check("…never turned away: the saved login was sent", MembersSite.refused == 0)
            with suppress(TimeoutError):
                e2e.wait_for(lambda: saved_cookies(root) == 0, "the login to go", timeout=10)
            check("and the login is deleted once it's done", saved_cookies(root) == 0)
            left = [p.name for p in downloads.rglob("*") if p.is_file() and p != target]
            check(f"nothing else is left behind {left or ''}".rstrip(), left == [])
        if len(e2e.FAILED) > failed_before:
            say(f"    ranges from {MembersSite.starts}, refused {MembersSite.refused}", err=True)
            for log in sorted(Path(env["XDG_STATE_HOME"]).rglob("*.log")):
                tail = log.read_text(encoding="utf-8").splitlines()[-25:]
                say(f"--- the end of {log.name}:", *tail, err=True)
    site.shutdown()


def main(browser: str) -> int:
    build = ["npm", "run", "-s", "build"]  # npm from PATH, as `npm test`
    subprocess.run(build, cwd=e2e.EXTENSION, check=True, capture_output=True)  # noqa: S603
    scenario(browser, "ended", signal.SIGTERM)
    scenario(browser, "killed", signal.SIGKILL)
    failed = len(e2e.FAILED)
    say("All checks passed." if not failed else f"{failed} check(s) failed.")
    return 0 if not failed else 1


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in LAUNCHERS:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
