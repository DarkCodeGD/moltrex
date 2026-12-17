# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end, with a real Firefox: the bypass key lets the browser have exactly one download
(D70, D77). Real clicks, with the rules on "ask":

    Alt+click ──► Firefox downloads it, Moltrex doesn't ask
    cancel it, click again without Alt ──► Moltrex asks

Firefox alone does nothing for Alt+click on a link, so this can only be seen there.
`e2e_catch.py` checks Chrome's and Brave's Alt+click. For the three ways a page links a file.

    uv run python scripts/e2e_bypass_key.py

Needs what `e2e_cold_start.py` needs, and like it isn't part of `check.sh`: ~1 minute.
"""

from __future__ import annotations

import http.server
import sys
import tempfile
import threading
import time
from pathlib import Path

import e2e_catch as e2e
from e2e_catch import COOKIE, QUIET, REPO, check, running, say, wait_for
from e2e_cold_start import DOWNLOADS, Marionette, asking_env, automated_firefox, build, log_of

LINKS = {"/plain": "", "/new-tab": ' target="_blank"', "/download": " download"}
ALT = "\ue00a"  # WebDriver's code for the key
FORGET = """
const done = arguments[arguments.length - 1];
(async () => {
  const { Downloads } = ChromeUtils.importESModule("resource://gre/modules/Downloads.sys.mjs");
  const list = await Downloads.getList(Downloads.ALL);
  for (const d of await list.getAll()) {
    await list.remove(d);
    await d.finalize(true);
  }
  done(true);
})().catch((e) => done(String(e)));
"""


class Site(e2e.Site):
    def do_GET(self) -> None:
        if self.path in LINKS:
            style = "position:fixed;left:0;top:0;padding:40px"
            link = f'<a href="/file.iso"{LINKS[self.path]} style="{style}"><b>ISO</b></a>'
            login = f"{COOKIE}; Path=/"
            self._send(200, link.encode(), Content_Type="text/html", Set_Cookie=login)
        else:
            super().do_GET()


def click(firefox: Marionette, *, alt: bool) -> None:
    firefox("Marionette:SetContext", value="content")
    mouse = [
        {"type": "pointerMove", "x": 50, "y": 50, "duration": 0},
        {"type": "pointerDown", "button": 0},
        {"type": "pointerUp", "button": 0},
    ]
    actions: list[dict[str, object]] = [{"type": "pointer", "id": "mouse", "actions": mouse}]
    if alt:
        pause = {"type": "pause"}
        keys = [{"type": "keyDown", "value": ALT}, pause, pause, {"type": "keyUp", "value": ALT}]
        actions.append({"type": "key", "id": "keys", "actions": keys})
    firefox("WebDriver:PerformActions", actions=actions)
    firefox("WebDriver:ReleaseActions")


def main() -> int:
    say("Building the extension, then clicking with and without Alt in Firefox…")
    build()
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="moltrex-e2e-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        env = asking_env(root)
        manifest, log = e2e.has_run_here("firefox", env), log_of(env)
        moltrex = [str(REPO / ".venv" / "bin" / "moltrex"), "--background"]
        with running(moltrex, env=env, **QUIET):
            wait_for(manifest.exists, "Moltrex writing the browser's manifest")
            wait_for(lambda: "Window shows" in log.read_text("utf-8"), "Moltrex starting")
            with automated_firefox(env, root) as firefox:
                home = firefox("WebDriver:GetWindowHandle")["value"]
                for page in LINKS:
                    say(f"A link like {page}:")
                    firefox("WebDriver:Navigate", url=f"http://127.0.0.1:{site.server_port}{page}")
                    time.sleep(0.5)  # the content script has read the key from the cached rules
                    for alt in (True, False, False, True, True, False):
                        said = len(log.read_text("utf-8"))
                        click(firefox, alt=alt)
                        time.sleep(2)
                        asked = "bytes): ask" in log.read_text("utf-8")[said:]
                        started = len(firefox.chrome(DOWNLOADS)) == 1
                        if alt:
                            check("Alt+click: Firefox just downloads it", started and not asked)
                        else:
                            check("a click: Moltrex asks", started and asked)
                        firefox.chrome(FORGET)
                        firefox("Marionette:SetContext", value="content")
                        firefox("WebDriver:SwitchToWindow", handle=home)
        if e2e.FAILED:
            say(f"--- the end of {log.name}:", *log.read_text("utf-8").splitlines()[-25:], err=True)
    site.shutdown()
    say("All checks passed." if not e2e.FAILED else f"{len(e2e.FAILED)} check(s) failed.")
    return 0 if not e2e.FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
