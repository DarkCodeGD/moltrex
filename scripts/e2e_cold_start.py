# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end, with a real Firefox: a download while Moltrex is closed (D76). The browser starts
Moltrex and hands the download over before its window is up. Nothing is mocked:

    a click on a download ──► Moltrex starts ──► it asks, and Firefox's copy waits paused
    right-click, "Download link with Moltrex" ──► Moltrex starts ──► it downloads, Firefox doesn't

The right-click is a real one in Firefox's own menu, through Marionette (Firefox's automation
port), in a throwaway home and profile. Both are done twice, as a second start has more to load.

    uv run python scripts/e2e_cold_start.py

Needs `firefox` and `npm ci` in extension/. Not part of `check.sh`: it takes ~1 minute. Firefox
only: what it tests is Moltrex's start, which is the same for every browser.
"""

from __future__ import annotations

import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import e2e_catch as e2e
from e2e_catch import COOKIE, EXTENSION, QUIET, REPO, check, running, say, wait_for

DESKTOP = ("WAYLAND_DISPLAY", "DISPLAY", "SSH_ASKPASS", "DBUS_SESSION_BUS_ADDRESS")
PREFS = {
    "browser.download.always_ask_before_handling_new_types": False,
    "browser.shell.checkDefaultBrowser": False,
    "datareporting.policy.dataSubmissionEnabled": False,
}
RIGHT_CLICK = """
const done = arguments[arguments.length - 1];
(async () => {
  const win = Services.wm.getMostRecentWindow("navigator:browser");
  const menu = win.document.getElementById("contentAreaContextMenu");
  const shown = new Promise((r) => menu.addEventListener("popupshown", r, { once: true }));
  const page = win.gBrowser.selectedBrowser.getBoundingClientRect();
  for (const type of ["mousedown", "mouseup", "contextmenu"])
    win.synthesizeMouseEvent(type, page.left + 30, page.top + 30, { button: 2, clickCount: 1 });
  await shown;
  await new Promise((r) => setTimeout(r, 400)); // the add-ons' entries arrive a moment later
  const item = [...menu.querySelectorAll("menuitem")].find((i) => /Moltrex/.test(i.label));
  if (item) menu.activateItem(item);
  done(item !== undefined);
})().catch((e) => done(String(e)));
"""
DOWNLOADS = """
const done = arguments[arguments.length - 1];
(async () => {
  const { Downloads } = ChromeUtils.importESModule("resource://gre/modules/Downloads.sys.mjs");
  const all = await (await Downloads.getList(Downloads.ALL)).getAll();
  done(all.map((d) => (d.succeeded ? "done" : d.canceled ? "paused" : "going")));
})().catch((e) => done(String(e)));
"""


class Site(e2e.Site):
    def do_GET(self) -> None:
        if self.path == "/links":
            page = b'<a id="iso" href="/file.iso" style="position:fixed;left:0;top:0;padding:40px">'
            login = f"{COOKIE}; Path=/"
            self._send(200, page + b"ISO</a>", Content_Type="text/html", Set_Cookie=login)
        else:
            super().do_GET()


class Marionette:
    """Firefox's automation port: `length:json`, one answer per command."""

    def __init__(self, port: int) -> None:
        def listening() -> bool:
            try:
                self._sock = socket.create_connection(("127.0.0.1", port))
            except OSError:
                return False
            return True

        wait_for(listening, "Firefox")
        self._reader = self._sock.makefile("rb")
        self._read()  # its greeting

    def _read(self) -> Any:
        digits = b""
        while (char := self._reader.read(1)) != b":":
            digits += char
        return json.loads(self._reader.read(int(digits)))

    def __call__(self, command: str, **params: object) -> Any:
        body = json.dumps([0, 1, command, params]).encode()
        self._sock.sendall(b"%d:%s" % (len(body), body))
        _, _, error, result = self._read()
        if error:
            raise RuntimeError(f"{command}: {error['message']}")
        return result

    def chrome(self, script: str) -> Any:
        """Run a script in Firefox's own window, not the page."""
        self("Marionette:SetContext", value="chrome")
        return self("WebDriver:ExecuteAsyncScript", script=script, args=[])["value"]


def moltrexes(home: str) -> list[int]:
    """The Moltrexes running in this throwaway home, whoever started them: never your own."""
    found: list[int] = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
            mine = f"HOME={home}".encode() in (proc / "environ").read_bytes().split(b"\0")
        except OSError:  # ended meanwhile, or someone else's
            continue
        if mine and b"--background" in args:
            found.append(int(proc.name))
    return found


def stop_moltrex(home: str) -> None:
    for pid in moltrexes(home):
        os.kill(pid, signal.SIGTERM)
    wait_for(lambda: not moltrexes(home), "Moltrex quitting")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def automated_firefox(env: dict[str, str], root: Path) -> Iterator[Marionette]:
    """A headless Firefox with a profile of its own and the extension's dev build in it."""
    profile, port = root / "profile", free_port()
    profile.mkdir()
    prefs = {**PREFS, "marionette.port": port}
    (profile / "user.js").write_text(
        "".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items()),
        encoding="utf-8",
    )
    args = ["firefox", "--headless", "--marionette", "--no-remote", "--profile", str(profile)]
    with running(args, env=env, **QUIET):
        firefox = Marionette(port)
        firefox("WebDriver:NewSession", capabilities={})
        firefox("Addon:Install", path=str(EXTENSION / "dist" / "firefox"), temporary=True)
        time.sleep(2)  # its background script starts up
        yield firefox


def asking_env(root: Path) -> dict[str, str]:
    """A throwaway home with the rules on "ask", cut off from the desktop."""
    env = e2e.isolated_env(root)
    for name in DESKTOP:
        env.pop(name, None)
    env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"  # for Firefox's own window: menus, downloads
    settings = Path(env["XDG_CONFIG_HOME"]) / "moltrex" / "settings.toml"
    settings.write_text('[browser]\nwhen = "ask"\n', encoding="utf-8")
    return env


def log_of(env: dict[str, str]) -> Path:
    return Path(env["XDG_STATE_HOME"]) / "moltrex" / "log" / "moltrex.log"


def build() -> None:
    command = ["npm", "run", "-s", "build"]  # npm from PATH, as `npm test`
    subprocess.run(command, cwd=EXTENSION, check=True, capture_output=True)  # noqa: S603


def click(firefox: Marionette, base: str, *, menu: bool) -> None:
    firefox("Marionette:SetContext", value="content")
    firefox("WebDriver:Navigate", url=f"{base}/links")
    if menu:
        check("the right-click menu offers Moltrex", firefox.chrome(RIGHT_CLICK) is True)
        return
    link = firefox("WebDriver:FindElement", using="css selector", value="#iso")["value"]
    firefox("WebDriver:ElementClick", id=next(iter(link.values())))


def main() -> int:
    say("Building the extension, then downloading in Firefox with Moltrex closed…")
    build()
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{site.server_port}"
    with tempfile.TemporaryDirectory(prefix="moltrex-e2e-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        env = asking_env(root)
        manifest = e2e.has_run_here("firefox", env)
        log = log_of(env)
        with running([str(REPO / ".venv" / "bin" / "moltrex"), "--background"], env=env, **QUIET):
            wait_for(manifest.exists, "Moltrex writing the browser's manifest")
            wait_for(lambda: "Window shows" in log.read_text("utf-8"), "Moltrex starting")
            stop_moltrex(env["HOME"])
        with automated_firefox(env, root) as firefox:
            try:
                for menu in (False, True, False, True):
                    before, said = len(firefox.chrome(DOWNLOADS)), len(log.read_text("utf-8"))
                    say("Right-click, Moltrex closed:" if menu else "A click, Moltrex closed:")
                    click(firefox, base, menu=menu)
                    time.sleep(6)
                    check("Firefox started Moltrex", len(moltrexes(env["HOME"])) == 1)
                    new = log.read_text("utf-8")[said:]
                    now = firefox.chrome(DOWNLOADS)
                    if menu:
                        check("…which took the link", ": added http" in new)
                        check("…and Firefox didn't download it", len(now) == before)
                    else:
                        check("…which asks about it", "bytes): ask" in new)
                        check(
                            "…while Firefox's copy waits paused",
                            len(now) == before + 1 and now[-1] == "paused",
                        )
                    stop_moltrex(env["HOME"])
                    time.sleep(1)
            finally:
                stop_moltrex(env["HOME"])
        if e2e.FAILED:
            say(f"--- the end of {log.name}:", *log.read_text("utf-8").splitlines()[-25:], err=True)
    site.shutdown()
    say("All checks passed." if not e2e.FAILED else f"{len(e2e.FAILED)} check(s) failed.")
    return 0 if not e2e.FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
