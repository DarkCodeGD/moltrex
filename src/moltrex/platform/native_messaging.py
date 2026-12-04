# SPDX-License-Identifier: GPL-3.0-or-later
"""Telling each browser where Moltrex's native-messaging host is (D18, D60; golden rule 8).

A browser finds a native-messaging host through a small JSON manifest in a folder of its own.
This module knows those folders and writes, checks and removes Moltrex's manifest in each.
The identity it registers (the manifest's name, the extension ids) comes from the caller, so
this stays pure OS knowledge. The Phase 0 spike settled the folders on Fedora 44:

- **Firefox** reads `~/.mozilla/native-messaging-hosts`, even when its profile lives in the
  newer `~/.config/mozilla/firefox` (Mozilla bug 2005167). Creating that folder doesn't move
  the profile, but `~/.mozilla/firefox` itself must never be created.
- **Each Chromium browser** reads `~/.config/<its folder>/NativeMessagingHosts`, not its
  `--user-data-dir`, so each needs its own copy.

A manifest is only written for a browser that has run on this account (its folder exists), so
Moltrex never leaves folders behind for browsers you don't use. `install` runs at every start,
which also picks up a browser installed since and repairs a manifest that points at an old
place (a moved checkout, an updated install). System-wide manifests from the distro packages
are Phase 10's.

Linux only for now: Windows registers hosts in the registry, and macOS uses other folders.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

SUPPORTED = sys.platform.startswith("linux")
HOST_COMMAND = "moltrex-nmhost"
DESCRIPTION = "Moltrex: hands the browser's downloads to the Moltrex download manager"


@dataclass(frozen=True, slots=True)
class Browser:
    key: str  # stable: settings and logs refer to it
    name: str  # as people know it
    family: Literal["firefox", "chromium"]
    roots: tuple[Path, ...]  # any of these existing means the browser has run here
    hosts: Path  # where its native-messaging manifests go


@dataclass(frozen=True, slots=True)
class Identity:
    """Who Moltrex is to the browsers: the manifest's name and the extensions allowed in."""

    name: str
    firefox_id: str
    chromium_ids: frozenset[str]


class State(StrEnum):
    READY = "ready"  # the manifest is there and right
    MISSING = "missing"  # the browser is here, the manifest isn't
    OUTDATED = "outdated"  # a manifest is there but says something else
    NO_BROWSER = "no_browser"  # the browser hasn't run on this account


@dataclass(frozen=True, slots=True)
class Status:
    browser: Browser
    state: State


def browsers(home: Path | None = None, config: Path | None = None) -> list[Browser]:
    """The browsers Moltrex knows how to reach, in the order Settings lists them."""
    if not SUPPORTED:
        return []
    home = Path.home() if home is None else home
    config = _xdg_config(home) if config is None else config

    def chromium(key: str, name: str, folder: str) -> Browser:
        root = config / folder
        return Browser(key, name, "chromium", (root,), root / "NativeMessagingHosts")

    return [
        Browser(
            "firefox",
            "Firefox",
            "firefox",
            (home / ".mozilla", config / "mozilla" / "firefox"),
            home / ".mozilla" / "native-messaging-hosts",
        ),
        chromium("chrome", "Google Chrome", "google-chrome"),
        chromium("chromium", "Chromium", "chromium"),
        chromium("brave", "Brave", "BraveSoftware/Brave-Browser"),
        chromium("edge", "Microsoft Edge", "microsoft-edge"),
        chromium("vivaldi", "Vivaldi", "vivaldi"),
    ]


def host_executable() -> Path | None:
    """The installed `moltrex-nmhost`: next to this Python (a venv, a package), else on PATH."""
    beside = Path(sys.executable).with_name(HOST_COMMAND)
    if beside.is_file() and os.access(beside, os.X_OK):
        return beside
    found = shutil.which(HOST_COMMAND)
    return Path(found) if found else None


def manifest(browser: Browser, identity: Identity, host: Path) -> dict[str, object] | None:
    """The manifest this browser should have, or None if it has no extension id to allow yet."""
    content: dict[str, object] = {
        "name": identity.name,
        "description": DESCRIPTION,
        "path": str(host),
        "type": "stdio",
    }
    if browser.family == "firefox":
        content["allowed_extensions"] = [identity.firefox_id]
    elif identity.chromium_ids:
        content["allowed_origins"] = [
            f"chrome-extension://{i}/" for i in sorted(identity.chromium_ids)
        ]
    else:
        return None
    return content


def manifest_path(browser: Browser, identity: Identity) -> Path:
    return browser.hosts / f"{identity.name}.json"


def check(identity: Identity, host: Path, found: Iterable[Browser] | None = None) -> list[Status]:
    """Where each browser stands, without changing anything."""
    return [_status(b, identity, host) for b in (browsers() if found is None else found)]


def install(identity: Identity, host: Path, found: Iterable[Browser] | None = None) -> list[Status]:
    """Write or repair the manifest of every browser that has run here. A manifest that's
    already right isn't touched. Returns where each browser stands afterwards."""
    result: list[Status] = []
    for browser in browsers() if found is None else found:
        status = _status(browser, identity, host)
        wanted = manifest(browser, identity, host)
        if status.state in (State.MISSING, State.OUTDATED) and wanted is not None:
            try:
                _write(manifest_path(browser, identity), wanted)
                status = Status(browser, State.READY)
                log.info("Set up %s to reach Moltrex", browser.name)
            except OSError as exc:
                log.warning("Couldn't set up %s to reach Moltrex: %s", browser.name, exc)
        result.append(status)
    return result


def remove(identity: Identity, found: Iterable[Browser] | None = None) -> list[Path]:
    """Delete Moltrex's manifests (and nothing else). Returns the files removed."""
    removed: list[Path] = []
    for browser in browsers() if found is None else found:
        path = manifest_path(browser, identity)
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            log.warning("Couldn't remove %s: %s", path, exc)
            continue
        removed.append(path)
    return removed


def _status(browser: Browser, identity: Identity, host: Path) -> Status:
    if not any(root.is_dir() for root in browser.roots):
        return Status(browser, State.NO_BROWSER)
    wanted = manifest(browser, identity, host)
    path = manifest_path(browser, identity)
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Status(browser, State.MISSING)
    except (OSError, ValueError):
        return Status(browser, State.OUTDATED)  # unreadable or broken: rewrite it
    return Status(browser, State.READY if current == wanted else State.OUTDATED)


def _write(path: Path, content: dict[str, object]) -> None:
    """Atomically, readable by the browser (0644): a half-written manifest is a broken one.
    The temporary file's name is unique, because two writers can meet: the start's set-up
    thread and Settings → Browser's check (D68). With one shared name, the second rename
    found nothing to rename and that browser was reported as unreachable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(content, indent=2) + "\n")
        Path(temporary).chmod(0o644)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _xdg_config(home: Path) -> Path:
    configured = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(configured) if Path(configured).is_absolute() else home / ".config"


def names(statuses: Sequence[Status], state: State) -> list[str]:
    return [s.browser.name for s in statuses if s.state is state]
