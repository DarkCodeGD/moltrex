# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end, with real browsers: a signed link expires halfway through a download, and a fresh
one continues the same file (D73). Nothing is mocked but the press of the button:

    a page with a signed link ──► the browser + the extension ──► Moltrex downloads, with Range
    the link expires halfway  ──► the download stops, its card offers "Get a new link"
    the button (pressed here by `Driver`, through the same call the window makes)
        ──► the extension opens the page in a new tab ──► its fresh link is clicked
        ──► Moltrex recognises the file and goes on from where it stopped

It's made hard on purpose: the file is on another host, so the referrer is cut down to the
page's site and only the tab says which page it was; by then the rules leave every download to
the browser; and the expired link answers 403 in one run and 200 with a sign-in page in the
other, which must not overwrite what's there.

    uv run python scripts/e2e_new_link.py chrome
    uv run python scripts/e2e_new_link.py firefox

Needs what `e2e_catch.py` needs, and like it isn't part of `check.sh`: ~20 s per browser.
"""

from __future__ import annotations

import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlsplit

import e2e_catch as e2e
from e2e_catch import DATA, HOST_MANIFEST, LAUNCHERS, QUIET, REPO, SIZE, check, running, say

NAME = "Lumen-Signed.iso"
EXPIRE_AFTER = SIZE // 4  # bytes Moltrex gets from the first link before it expires
LOGIN_PAGE = b"<!doctype html><title>Sign in</title><p>Your session ran out.</p>"


class SignedSite(http.server.BaseHTTPRequestHandler):
    """/downloads/lumen has a link that's signed afresh at every visit, and clicks it. Only the
    newest signature works, and the first one expires once Moltrex has had EXPIRE_AFTER bytes."""

    lock: ClassVar[threading.Lock] = threading.Lock()
    visits: ClassVar[list[str]] = []
    expired_says: ClassVar[str] = "403"
    signature: ClassVar[int] = 0
    served: ClassVar[dict[int, int]] = {}  # signature -> bytes sent to ranged requests
    starts: ClassVar[list[tuple[int, int]]] = []  # (signature, first byte) of those requests
    refused: ClassVar[int] = 0

    @classmethod
    def reset(cls, expired_says: str) -> None:
        cls.expired_says = expired_says
        cls.visits, cls.served, cls.starts = [], {}, []
        cls.signature = cls.refused = 0

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, code: int, body: bytes = b"", kind: str = "text/html") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        cls = type(self)
        parts = urlsplit(self.path)
        if parts.path == "/wait":  # the browser loads the add-on meanwhile
            self._send(200, b'<meta http-equiv="refresh" content="6;url=/downloads/lumen">')
        elif parts.path == "/downloads/lumen":
            with cls.lock:
                cls.visits.append(self.path)
                cls.signature += 1
                # `localhost` is another origin than 127.0.0.1: the browser sends it only the
                # site as the referrer (strict-origin-when-cross-origin, every browser's default)
                port = self.server.server_address[1]
                link = f"http://localhost:{port}/file?signature={cls.signature}"
            page = f"""<!doctype html><title>Lumen</title><a id=iso href="{link}">ISO</a>
                <script>setTimeout(() => document.getElementById("iso").click(), 1500)</script>"""
            self._send(200, page.encode())
        elif parts.path == "/file":
            self._file(int(parse_qs(parts.query)["signature"][0]))
        else:
            if parts.path != "/favicon.ico":
                cls.visits.append(self.path)
            self._send(404)

    def _file(self, signature: int) -> None:
        cls = type(self)
        if not self._valid(signature):
            cls.refused += 1
            if cls.expired_says == "403":
                self._send(403, b"Request has expired")
            else:
                self._send(200, LOGIN_PAGE)
            return
        asked = re.match(r"bytes=(\d+)-(\d*)$", self.headers.get("Range", ""))
        start = int(asked[1]) if asked else 0
        end = int(asked[2]) + 1 if asked and asked[2] else SIZE
        self.send_response(206 if asked else 200)
        self.send_header("Content-Type", "application/x-iso9660-image")
        self.send_header("Content-Disposition", f'attachment; filename="{NAME}"')
        self.send_header("ETag", '"lumen-44"')
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start))
        if asked:
            self.send_header("Content-Range", f"bytes {start}-{end - 1}/{SIZE}")
            cls.starts.append((signature, start))
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            for at in range(start, end, 16 * 1024):
                if not self._valid(signature):
                    self.connection.close()  # expired: the server hangs up mid-file
                    return
                piece = DATA[at : min(at + 16 * 1024, end)]
                self.wfile.write(piece)
                if asked:
                    with cls.lock:
                        cls.served[signature] = cls.served.get(signature, 0) + len(piece)
                time.sleep(0.02)

    def _valid(self, signature: int) -> bool:
        cls = type(self)
        return signature > 1 or cls.served.get(1, 0) < EXPIRE_AFTER


# --- Moltrex, with someone to press the button ----------------------------------------------------


def app(report: Path) -> int:
    """The real app, started the real way, with `Driver` for a window."""
    from moltrex import app as moltrex

    return moltrex.run(background=True, window=Driver(report))


class Driver:
    """Waits for the download to fail, sets the rules against it, then presses "Get a new link"
    the way the window does (`AppController.getNewLink`), and reports how it all ended."""

    def __init__(self, report: Path) -> None:
        self.report = report

    def __call__(
        self,
        core: Any,
        on_show: object,
        /,
        *,
        on_asker: object,
        browser_check: object,
        link_opener: Callable[[Any], Future[bool]] | None,
    ) -> int:
        from moltrex.browser.pages import page_of
        from moltrex.core.api import CoreAPI
        from moltrex.core.job import JobState

        del on_show, on_asker, browser_check
        assert link_opener is not None  # noqa: S101 - a script's own sanity check
        jobs = lambda: core.call(CoreAPI.list_jobs).result(10)  # noqa: E731
        said: dict[str, object] = {}
        with suppress(TimeoutError):
            e2e.wait_for(lambda: any(j.state is JobState.FAILED for j in jobs()), "the expiry")
            [job] = jobs()
            said |= {"error": job.error.kind.value, "had": job.size_done, "page": page_of(job)}
            core.call(CoreAPI.update_settings, {"browser": {"when": "leave"}}).result(10)
            said["opened"] = link_opener(job).result(10)
            e2e.wait_for(lambda: any(j.state is JobState.DONE for j in jobs()), "the rest")
        said["jobs"] = [[j.id, j.state.value] for j in jobs()]
        self.report.write_text(json.dumps(said), encoding="utf-8")
        while True:  # until it's told to stop, like a window in the tray
            time.sleep(1)


# --- the run ------------------------------------------------------------------------------------


def scenario(browser: str, expired_says: str) -> None:
    say(f"A link that expires with {expired_says}, in {browser}:")
    SignedSite.reset(expired_says)
    site = http.server.ThreadingHTTPServer(("", 0), SignedSite)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{site.server_port}"
    with tempfile.TemporaryDirectory(prefix="moltrex-e2e-") as folder:
        root = Path(folder)
        env = e2e.isolated_env(root)
        home, config = Path(env["HOME"]), Path(env["XDG_CONFIG_HOME"])
        if browser == "chrome":
            (config / "google-chrome").mkdir()
            manifest = config / "google-chrome" / "NativeMessagingHosts" / HOST_MANIFEST
        else:
            (home / ".mozilla").mkdir()
            manifest = home / ".mozilla" / "native-messaging-hosts" / HOST_MANIFEST
        report = root / "report.json"
        python = str(REPO / ".venv" / "bin" / "python")
        failed_before = len(e2e.FAILED)
        with running([python, __file__, "--app", str(report)], env=env, **QUIET):
            e2e.wait_for(manifest.exists, "Moltrex writing the browser's manifest")
            with LAUNCHERS[browser](env, root, f"{base}/wait", manifest):
                with suppress(TimeoutError):
                    e2e.wait_for(report.exists, "the report", timeout=130)
                time.sleep(1)  # the browser drops its own copy
                look(json.loads(report.read_text("utf-8")) if report.exists() else {}, home, base)
                left = [p.name for p in (home / "Downloads").glob("*") if p.is_file()]
                left += [p.name for p in (root / "chrome-dl").glob("*")]
                check(f"the browser kept no copy of its own {left or ''}".rstrip(), left == [])
        if len(e2e.FAILED) > failed_before:
            say(f"    visits {SignedSite.visits}, starts {SignedSite.starts}", err=True)
            say(f"    served {SignedSite.served}, refused {SignedSite.refused}", err=True)
            for log in sorted(Path(env["XDG_STATE_HOME"]).rglob("*.log")):
                tail = log.read_text(encoding="utf-8").splitlines()[-25:]
                say(f"--- the end of {log.name}:", *tail, err=True)
    site.shutdown()


def look(said: dict[str, Any], home: Path, base: str) -> None:
    wanted = "http_403" if SignedSite.expired_says == "403" else "http_410"
    check(f"the download stopped when its link expired ({said.get('error')})",
          said.get("error") == wanted)  # fmt: skip
    had = int(said.get("had") or 0)
    check(f"…keeping the {had // 1024} KiB it had", had > 0)
    check("Moltrex knows the page, though the referrer names only its site",
          said.get("page") == f"{base}/downloads/lumen")  # fmt: skip
    check("the extension opened that page", said.get("opened") is True)
    check("…once", SignedSite.visits == ["/downloads/lumen"] * 2)
    jobs = said.get("jobs") or []
    check('the new link continued the same download, though the rules now say "leave"',
          len(jobs) == 1 and jobs[0][1] == "done")  # fmt: skip
    again = [start for signature, start in SignedSite.starts if signature == 2]
    total = sum(SignedSite.served.values())
    # A hung-up connection loses what hadn't been written yet: a little is fetched twice.
    check(f"…without starting over ({SignedSite.served.get(2, 0) // 1024} KiB of "
          f"{SIZE // 1024} still to get)",
          bool(again) and SignedSite.served.get(2, 0) < SIZE and total < SIZE * 1.25)  # fmt: skip
    target = home / "Downloads" / "Disk images" / NAME
    check("and every byte is the same", target.exists() and target.read_bytes() == DATA)


def main(browser: str) -> int:
    build = ["npm", "run", "-s", "build"]  # npm from PATH, as `npm test`
    subprocess.run(build, cwd=e2e.EXTENSION, check=True, capture_output=True)  # noqa: S603
    for expired_says in ("403", "a sign-in page"):
        scenario(browser, expired_says)
    failed = len(e2e.FAILED)
    say("All checks passed." if not failed else f"{failed} check(s) failed.")
    return 0 if not failed else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--app":
        sys.exit(app(Path(sys.argv[2])))
    if len(sys.argv) != 2 or sys.argv[1] not in LAUNCHERS:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
