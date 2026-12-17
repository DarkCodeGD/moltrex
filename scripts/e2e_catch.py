# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end, with real browsers: a download behind a login, caught by the extension and
finished by Moltrex (D57, D65). Nothing is mocked:

    a local site  ──(login cookie, then a slow file)──►  Chrome, Brave or Firefox + the extension
                                                              │ pause, catch
                                                              ▼
    Moltrex (`--background`, offscreen, `when = "take"`) downloads it with the browser's cookie;
    the browser's copy is cancelled and erased.

Everything runs in a throwaway home folder: Moltrex, the browser and their native-messaging
manifests never touch your own. Needs `google-chrome`, `brave-browser` and/or `firefox`, and
`npm ci` in extension/.

    uv run python scripts/e2e_catch.py chrome
    uv run python scripts/e2e_catch.py brave
    uv run python scripts/e2e_catch.py firefox

Exits 0 when every check passes, and prints the end of Moltrex's log when one fails. Not part of
`check.sh`: it needs real browsers and takes ~20 s per browser.
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from functools import partial
from pathlib import Path
from typing import IO, Any, ClassVar

REPO = Path(__file__).resolve().parents[1]
EXTENSION = REPO / "extension"
HOST_MANIFEST = "io.github.darkcodegd.moltrex.json"
CHROMIUM_ID = "bphpahopimfacbhifdijipgaecfbohae"  # the pinned dev key (D61)
NAME = "Lumen-E2E.iso"
SIZE = 8 * 1024 * 1024
DATA = bytes((i * 7) % 251 for i in range(SIZE))
COOKIE = "session=letmein"
SUMS = b"0123abcd  Lumen-E2E.iso\n"
WAIT = 60.0
QUIET: dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}

Launcher = Callable[[dict[str, str], Path, str, Path], AbstractContextManager["Pages | None"]]


def say(*lines: str, err: bool = False) -> None:
    stream = sys.stderr if err else sys.stdout
    stream.write("".join(f"{line}\n" for line in lines))
    stream.flush()


FAILED: list[str] = []


def check(what: str, ok: bool) -> None:
    say(f"  {'PASS' if ok else 'FAIL'}  {what}")
    if not ok:
        FAILED.append(what)


# --- the website --------------------------------------------------------------------------------


class Site(http.server.BaseHTTPRequestHandler):
    """/wait gives the browser time to load the add-on, /start logs in (a cookie set on a
    redirect, as many sites do), /file.iso is slow and only for logged-in visitors."""

    seen: ClassVar[list[dict[str, str]]] = []
    sums: ClassVar[list[dict[str, str]]] = []  # /SHA256SUMS: the right-click menu's link (D69)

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
        elif self.path == "/links":  # the bypass key's link (D70), where a click lands
            style = b"position:fixed;left:0;top:0;padding:40px"
            page = b'<a id="iso" href="/file.iso" style="' + style + b'">ISO</a>'
            self._send(200, page, Content_Type="text/html")
        elif self.path == "/start":
            self._send(302, Set_Cookie=f"{COOKIE}; Path=/", Location="/file.iso")
        elif self.path == "/file.iso":
            self._file()
        elif self.path == "/SHA256SUMS":
            self.sums.append({k: self.headers.get(k, "") for k in ("Cookie", "Referer")})
            ok = COOKIE in self.headers.get("Cookie", "")
            self._send(
                200 if ok else 403, SUMS if ok else b"log in first", Content_Type="text/plain"
            )
        else:
            self._send(404)

    def _file(self) -> None:
        wanted = ("Cookie", "Referer", "User-Agent")
        self.seen.append({k: self.headers.get(k, "") for k in wanted})
        if COOKIE not in self.headers.get("Cookie", ""):
            self._send(403, b"log in first")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-iso9660-image")
        self.send_header("Content-Disposition", f'attachment; filename="{NAME}"')
        self.send_header("Content-Length", str(SIZE))
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):  # the browser's cancelled copy
            for i in range(0, SIZE, 64 * 1024):
                self.wfile.write(DATA[i : i + 64 * 1024])
                time.sleep(0.02)  # ~3 s: the browser can't finish before the pause lands


# --- processes ------------------------------------------------------------------------------------


@contextmanager
def running(args: list[str], **options: Any) -> Iterator[subprocess.Popen[Any]]:
    """A process in its own session, killed with everything it started when the block ends."""
    proc = subprocess.Popen(args, start_new_session=True, **options)  # noqa: S603 - our own tools
    try:
        yield proc
    finally:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.wait(timeout=10)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue


def isolated_env(root: Path) -> dict[str, str]:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    homes = ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
    for var in (*homes, "XDG_RUNTIME_DIR"):
        folder = root / var.lower()
        folder.mkdir(mode=0o700)
        env[var] = str(folder)
    settings = Path(env["XDG_CONFIG_HOME"]) / "moltrex" / "settings.toml"
    settings.parent.mkdir()
    settings.write_text('[browser]\nwhen = "take"\n', encoding="utf-8")
    return env


def wait_for(done: Callable[[], bool], what: str, timeout: float = WAIT) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if done():
            return
        time.sleep(0.1)
    raise TimeoutError(what)


# --- the browsers -------------------------------------------------------------------------------


class Cdp:
    """Chrome DevTools Protocol over --remote-debugging-pipe: NUL-separated JSON."""

    def __init__(self, reader: IO[bytes], writer: IO[bytes]) -> None:
        self._reader, self._writer = reader, writer
        self._answers: dict[int, dict[str, Any]] = {}
        self._ready = threading.Condition()
        self._next = 0
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        buffer = b""
        while chunk := self._reader.read(1):
            buffer += chunk
            if chunk == b"\0":
                message = json.loads(buffer[:-1])
                buffer = b""
                if "id" in message:
                    with self._ready:
                        self._answers[message["id"]] = message
                        self._ready.notify_all()

    def __call__(self, method: str, session: str | None = None, **params: object) -> Any:
        self._next += 1
        ident = self._next
        message: dict[str, object] = {"id": ident, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        self._writer.write(json.dumps(message).encode() + b"\0")
        self._writer.flush()
        with self._ready:
            if not self._ready.wait_for(lambda: ident in self._answers, WAIT):
                raise TimeoutError(f"Chrome didn't answer {method}")
            answer = self._answers.pop(ident)
        if "error" in answer:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]


class Pages:
    """The extension's own pages in a real browser: open one, read or poke it with JavaScript."""

    def __init__(self, cdp: Cdp, origin: str) -> None:
        self._cdp = cdp
        self._origin = origin

    def open(self, page: str) -> str:
        target = self._cdp("Target.createTarget", url=f"{self._origin}/{page}")["targetId"]
        return self._cdp("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

    def run(self, session: str, expression: str) -> Any:
        """The expression's value; None while the page can't answer yet."""
        answer = self._cdp(
            "Runtime.evaluate", session, expression=expression, returnByValue=True,
            awaitPromise=True,
        )  # fmt: skip
        return answer.get("result", {}).get("value")

    def text(self, session: str, element: str) -> str:
        return self.run(session, f"document.getElementById({element!r})?.textContent ?? ''") or ""

    def tab(self, url: str) -> str:
        """A new tab at `url`, once its page has loaded."""
        target = self._cdp("Target.createTarget", url=url)["targetId"]
        session = self._cdp("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        wait_for(lambda: self.run(session, "document.readyState") == "complete", "the page")
        return session

    def alt_click(self, session: str, x: int, y: int) -> None:
        """A real click with Alt held: the browser's own input, so the page sees `isTrusted`."""
        for kind in ("mousePressed", "mouseReleased"):
            self._cdp(
                "Input.dispatchMouseEvent", session, type=kind, x=x, y=y, button="left",
                clickCount=1, modifiers=1,  # 1 is Alt
            )  # fmt: skip

    def worker(self) -> str:
        """A session in the extension's service worker, where the background runs."""
        targets = self._cdp("Target.getTargets")["targetInfos"]
        [target] = [
            t["targetId"] for t in targets
            if t["type"] == "service_worker" and t["url"].startswith(self._origin)
        ]  # fmt: skip
        return self._cdp("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]


@contextmanager
def chromium(
    program: str, env: dict[str, str], root: Path, url: str, manifest: Path
) -> Iterator[Pages | None]:
    """Chrome or Brave. Stable Chrome ignores --load-extension, so the extension goes in over a
    CDP pipe (Extensions.loadUnpacked). CDP refuses the default profile folder, so the browser
    gets its own, with the manifest Moltrex wrote copied in (as `npm run dev:chrome` does, D62)."""
    profile = root / "chrome-profile"
    (profile / "NativeMessagingHosts").mkdir(parents=True)
    shutil.copy(manifest, profile / "NativeMessagingHosts" / HOST_MANIFEST)
    to_chrome, from_chrome = os.pipe(), os.pipe()

    def pipes() -> None:
        os.dup2(to_chrome[0], 3)
        os.dup2(from_chrome[1], 4)

    args = [
        program, "--headless=new", f"--user-data-dir={profile}", "--no-first-run",
        "--remote-debugging-pipe", "--enable-unsafe-extension-debugging",
        # Chrome fetches its on-device AI models by itself, into the same download folder
        "--disable-features=OptimizationGuideModelDownloading,OptimizationHints",
        "about:blank",
    ]  # fmt: skip
    with running(args, env=env, preexec_fn=pipes, close_fds=False, **QUIET):
        os.close(to_chrome[0])
        os.close(from_chrome[1])
        cdp = Cdp(os.fdopen(from_chrome[0], "rb"), os.fdopen(to_chrome[1], "wb"))
        loaded = cdp("Extensions.loadUnpacked", path=str(EXTENSION / "dist" / "chromium"))
        check("the extension loads with its pinned id", loaded["id"] == CHROMIUM_ID)
        cdp("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(root / "chrome-dl"))
        target = cdp("Target.createTarget", url="about:blank")["targetId"]
        session = cdp("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        time.sleep(2)  # the service worker starts up
        cdp("Page.navigate", session, url=url)
        yield Pages(cdp, f"chrome-extension://{CHROMIUM_ID}")


@contextmanager
def firefox(env: dict[str, str], root: Path, url: str, manifest: Path) -> Iterator[Pages | None]:
    """web-ext, as `npm run dev:firefox`: Firefox reads the manifest from ~/.mozilla (D60).
    web-ext gives no handle on the extension's pages, so their checks run in Chrome only."""
    del manifest
    args = [
        "npx", "web-ext", "run", "--source-dir", "dist/firefox", "--target", "firefox-desktop",
        "--arg=--headless", "--no-reload", "--no-input", "--start-url", url,
        "--profile-create-if-missing", "--firefox-profile", str(root / "firefox-profile"),
        "--pref", "browser.download.always_ask_before_handling_new_types=false",
    ]  # fmt: skip
    with running(args, cwd=EXTENSION, env=env, **QUIET):
        yield None


LAUNCHERS: dict[str, Launcher] = {
    "chrome": partial(chromium, "google-chrome"),
    "brave": partial(chromium, "brave-browser"),
    "firefox": firefox,
}
#: Where each browser keeps its settings (Moltrex sets up the ones that have run here, D60),
#: and where Moltrex writes the browser's native-messaging manifest.
BROWSER_FOLDERS = {
    "chrome": ("XDG_CONFIG_HOME", "google-chrome", "NativeMessagingHosts"),
    "brave": ("XDG_CONFIG_HOME", "BraveSoftware/Brave-Browser", "NativeMessagingHosts"),
    "firefox": ("HOME", ".mozilla", "native-messaging-hosts"),
}


def has_run_here(browser: str, env: dict[str, str]) -> Path:
    """Make it look like `browser` has run in this home; returns the manifest Moltrex writes."""
    home, folder, hosts = BROWSER_FOLDERS[browser]
    used = Path(env[home]) / folder
    used.mkdir(parents=True)
    return used / hosts / HOST_MANIFEST


# --- the run ----------------------------------------------------------------------------------


def check_pages(pages: Pages, settings: Path) -> None:
    """The toolbar popup and the options page, through the real background, bridge and app
    (D58): what they show, and that a change lands in Moltrex's own settings."""

    def until(done: Callable[[], bool], what: str) -> bool:
        try:
            wait_for(done, what, timeout=15)
        except TimeoutError:
            return False
        return True

    popup = pages.open("popup.html")
    connected = until(lambda: pages.text(popup, "status-word") == "Connected", "the popup")
    check("the popup reaches Moltrex through the background (D58)", connected)
    shown = until(
        lambda: (
            "Lumen" in pages.text(popup, "downloads")
            or pages.run(popup, "!document.getElementById('nothing').hidden") is True
        ),
        "status",
    )
    check("…and lists what Moltrex has (get_status)", shown)

    options = pages.open("options.html")
    status = lambda: pages.text(options, "status-word")  # noqa: E731
    ready = until(lambda: status().startswith("Connected to Moltrex"), "options")
    check("the options page reaches Moltrex too", ready)
    pages.run(
        options,
        """
        document.getElementById('new-site').value = 'WWW.Files.E2E.example';
        document.getElementById('add-site').requestSubmit();
    """,
    )
    stored = lambda: settings.read_text("utf-8") if settings.exists() else ""  # noqa: E731
    saved = until(lambda: "files.e2e.example" in stored(), "site")
    saved = saved and "www.files" not in stored().lower()  # cleaned as the page shows it
    check("a site added there is saved in Moltrex's settings, cleaned", saved)

    pages.run(popup, "document.getElementById('catch').click()")
    off = until(lambda: 'when = "leave"' in stored(), "catching off")
    check('the popup\'s "Catch downloads" switch turns catching off in Moltrex', off)


def check_link_menu(pages: Pages, base: str, downloads: Path) -> None:
    """ "Download link with Moltrex" (D69): the entry exists, and a click on a link sends it to
    Moltrex, which fetches it with the browser's login cookie and the page as referrer. CDP
    can't open a context menu, so the click is the browser's own event, fired in the worker."""
    worker = pages.worker()
    exists = pages.run(
        worker,
        """new Promise((done) => chrome.contextMenus.update(
            "moltrex-download-link", {}, () => done(!chrome.runtime.lastError)))""",
    )
    check('the right-click menu has "Download link with Moltrex" (D69)', exists is True)
    can_click = pages.run(worker, "typeof chrome.contextMenus.onClicked.dispatch === 'function'")
    if not can_click:
        say("  SKIP  clicking it: this Chrome doesn't let a script fire the menu's event")
        return
    pages.run(
        worker,
        f"""chrome.tabs.query({{}}).then(([tab]) => chrome.contextMenus.onClicked.dispatch(
            {{menuItemId: "moltrex-download-link", linkUrl: "{base}/SHA256SUMS",
              pageUrl: "{base}/wait"}}, tab))""",
    )

    def fetched() -> bool:  # wherever Moltrex sorted it, maybe with a type-given ".txt"
        return any(p.read_bytes() == SUMS for p in downloads.rglob("SHA256SUMS*") if p.is_file())

    with suppress(TimeoutError):
        wait_for(fetched, "the link", timeout=20)
    check("…a click sends the link to Moltrex, which downloads it", fetched())
    if not fetched():
        say(*(f"    found: {p.relative_to(downloads)}" for p in downloads.rglob("*")), err=True)
    first = Site.sums[0] if Site.sums else {"Cookie": "", "Referer": ""}
    check("…with the browser's login cookie and the page as referrer",
          COOKIE in first["Cookie"] and first["Referer"] == f"{base}/wait")  # fmt: skip


def check_bypass(pages: Pages, base: str, root: Path, sorted_copy: Path) -> None:
    """The bypass key (D70): with "take" on, a link clicked with Alt held stays in the
    browser, through the content script on the page, and Moltrex never fetches it."""
    asked_before = len(Site.seen)
    tab = pages.tab(f"{base}/links")
    time.sleep(0.5)  # the content script has read the key from the cached rules
    pages.alt_click(tab, 20, 20)
    kept = root / "chrome-dl" / NAME
    with suppress(TimeoutError):
        wait_for(lambda: kept.exists() and kept.stat().st_size == SIZE, "the browser's copy")
    check("a link clicked with Alt held stays in the browser (D70)", kept.exists())
    others = [p.name for p in sorted_copy.parent.glob("*") if p != sorted_copy]
    check("…and Moltrex never fetched it", len(Site.seen) == asked_before + 1 and others == [])


def check_notice(pages: Pages) -> None:
    """Saying why, once (D71): a link Moltrex turns down goes to the browser, the toolbar icon
    gets its "!", and the popup shows Moltrex's reason, then clears the mark."""
    worker = pages.worker()
    pages.run(
        worker,
        """chrome.tabs.query({}).then(([tab]) => chrome.contextMenus.onClicked.dispatch(
            {menuItemId: "moltrex-download-link", linkUrl: "http:///no-host"}, tab))""",
    )
    badge = lambda: pages.run(worker, "chrome.action.getBadgeText({})")  # noqa: E731
    with suppress(TimeoutError):
        wait_for(lambda: badge() == "!", "the toolbar's mark", timeout=15)
    check('a link Moltrex turns down marks the toolbar icon with "!" (D71)', badge() == "!")
    popup = pages.open("popup.html")
    with suppress(TimeoutError):
        wait_for(lambda: pages.text(popup, "notice-text") != "", "the notice", timeout=15)
    words = pages.text(popup, "notice-text")
    check("…the popup says why, in Moltrex's words", "Moltrex said" in words)
    check("…and opening it clears the mark", badge() == "")
    if "Moltrex said" not in words:
        say(f"    the popup said: {words!r}", err=True)


def main(browser: str) -> int:
    say(f"Building the extension, then catching a logged-in download in {browser}…")
    build = ["npm", "run", "-s", "build"]  # npm from PATH, as `npm test`
    subprocess.run(build, cwd=EXTENSION, check=True, capture_output=True)  # noqa: S603
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{site.server_port}"
    with tempfile.TemporaryDirectory(prefix="moltrex-e2e-") as folder:
        root = Path(folder)
        env = isolated_env(root)
        home, config = Path(env["HOME"]), Path(env["XDG_CONFIG_HOME"])
        manifest = has_run_here(browser, env)
        moltrex = [str(REPO / ".venv" / "bin" / "moltrex"), "--background"]
        with running(moltrex, env=env, **QUIET):
            wait_for(manifest.exists, "Moltrex writing the browser's manifest")
            check(f"Moltrex set {browser} up at its start (D60)", True)
            target = home / "Downloads" / "Disk images" / NAME  # sorted by type: Moltrex's copy
            with LAUNCHERS[browser](env, root, f"{base}/wait", manifest) as pages:
                with suppress(TimeoutError):
                    wait_for(lambda: target.exists() and target.stat().st_size == SIZE, "file")
                time.sleep(1)  # the browser finishes cancelling its copy
                same = target.exists() and target.read_bytes() == DATA
                check("Moltrex downloaded it, every byte the same", same)
                left = [p.name for p in (home / "Downloads").glob("*") if p.is_file()]
                left += [p.name for p in (root / "chrome-dl").glob("*")]
                check("the browser's own copy is gone", left == [])
                logs = Path(env["XDG_STATE_HOME"]) / "moltrex" / "log" / "moltrex.log"
                said = logs.read_text("utf-8") if logs.exists() else ""
                check(  # Firefox lists a download before its size: the catcher waits for it
                    "…and the browser told Moltrex its size, so “Skip small files” can apply",
                    f"caught a download ({SIZE} bytes)" in said,
                )
                if pages is not None:
                    check_link_menu(pages, base, home / "Downloads")
                    check_bypass(pages, base, root, target)
                    check_notice(pages)
                    check_pages(pages, config / "moltrex" / "settings.toml")
        if FAILED:  # what Moltrex itself saw, before the folder goes
            for log in sorted(Path(env["XDG_STATE_HOME"]).rglob("*.log")):
                tail = log.read_text(encoding="utf-8").splitlines()[-25:]
                say(f"--- the end of {log.name}:", *tail, err=True)
    site.shutdown()
    by_moltrex = Site.seen[1:]  # the first request is the browser's own
    check("Moltrex asked for the file itself", len(by_moltrex) >= 1)
    for request in by_moltrex[:1]:
        check("…with the browser's login cookie (D56)", COOKIE in request["Cookie"])
        check("…its page as the referrer", request["Referer"] == f"{base}/wait")
        agent = "Firefox/" if browser == "firefox" else "Chrome/"
        check("…and the browser's user agent", agent in request["User-Agent"])
    say("All checks passed." if not FAILED else f"{len(FAILED)} check(s) failed.")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in LAUNCHERS:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
