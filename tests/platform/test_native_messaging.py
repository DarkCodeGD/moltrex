# SPDX-License-Identifier: GPL-3.0-or-later
"""The native-messaging manifests (D18, D60): written only for browsers that have run here,
where each browser really looks, never disturbing Firefox's profile, and repaired when stale."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import threading
from pathlib import Path

import pytest

from moltrex.nmhost import CHROMIUM_EXTENSION_IDS, IDENTITY
from moltrex.platform import native_messaging as nm
from moltrex.platform.native_messaging import State

pytestmark = pytest.mark.linux  # the Linux folders; Windows uses the registry (Phase 10)

REPO = Path(__file__).parents[2]
HOST = Path("/opt/moltrex/bin/moltrex-nmhost")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "browsers-home"


def found(home: Path) -> list[nm.Browser]:
    return nm.browsers(home, home / ".config")


def states(statuses: list[nm.Status]) -> dict[str, State]:
    return {s.browser.key: s.state for s in statuses}


def read(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_nothing_is_written_for_browsers_that_never_ran(home: Path) -> None:
    home.mkdir()
    result = nm.install(IDENTITY, HOST, found(home))
    assert set(states(result).values()) == {State.NO_BROWSER}
    assert list(home.iterdir()) == []  # not even an empty ~/.config/google-chrome


def test_firefox_gets_its_manifest_in_the_legacy_folder(home: Path) -> None:
    (home / ".mozilla" / "firefox").mkdir(parents=True)
    assert states(nm.install(IDENTITY, HOST, found(home)))["firefox"] is State.READY
    path = home / ".mozilla/native-messaging-hosts/io.github.darkcodegd.moltrex.json"
    assert read(path) == {
        "name": "io.github.darkcodegd.moltrex",
        "description": nm.DESCRIPTION,
        "path": str(HOST),
        "type": "stdio",
        "allowed_extensions": ["moltrex@darkcodegd.github.io"],
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o644  # the browser runs as us, but reads it


def test_a_firefox_on_the_xdg_layout_still_reads_mozilla_and_its_profile_is_left_alone(
    home: Path,
) -> None:
    (home / ".config" / "mozilla" / "firefox").mkdir(parents=True)
    assert states(nm.install(IDENTITY, HOST, found(home)))["firefox"] is State.READY
    assert (home / ".mozilla/native-messaging-hosts").is_dir()  # bug 2005167 (D18)
    assert not (home / ".mozilla/firefox").exists()  # that would move the profile


@pytest.mark.parametrize(
    ("key", "folder"),
    [
        ("chrome", "google-chrome"),
        ("chromium", "chromium"),
        ("brave", "BraveSoftware/Brave-Browser"),
        ("edge", "microsoft-edge"),
        ("vivaldi", "vivaldi"),
    ],
)
def test_each_chromium_browser_gets_its_own_copy(home: Path, key: str, folder: str) -> None:
    (home / ".config" / folder).mkdir(parents=True)
    result = states(nm.install(IDENTITY, HOST, found(home)))
    assert result[key] is State.READY
    assert [k for k, s in result.items() if s is State.READY] == [key]
    content = read(home / ".config" / folder / "NativeMessagingHosts" / f"{IDENTITY.name}.json")
    assert content["allowed_origins"] == ["chrome-extension://bphpahopimfacbhifdijipgaecfbohae/"]
    assert "allowed_extensions" not in content


def test_a_right_manifest_is_left_untouched(home: Path) -> None:
    (home / ".mozilla").mkdir(parents=True)
    nm.install(IDENTITY, HOST, found(home))
    path = home / ".mozilla/native-messaging-hosts" / f"{IDENTITY.name}.json"
    os.utime(path, (1, 1))
    assert states(nm.install(IDENTITY, HOST, found(home)))["firefox"] is State.READY
    assert path.stat().st_mtime == 1


@pytest.mark.parametrize("stale", ['{"path": "/old/place"}', "{not json", ""])
def test_a_stale_or_broken_manifest_is_seen_and_repaired(home: Path, stale: str) -> None:
    hosts = home / ".config/vivaldi/NativeMessagingHosts"
    hosts.mkdir(parents=True)
    (hosts / f"{IDENTITY.name}.json").write_text(stale, encoding="utf-8")
    assert states(nm.check(IDENTITY, HOST, found(home)))["vivaldi"] is State.OUTDATED
    assert states(nm.install(IDENTITY, HOST, found(home)))["vivaldi"] is State.READY
    assert read(hosts / f"{IDENTITY.name}.json")["path"] == str(HOST)


def test_a_moved_moltrex_repoints_every_manifest(home: Path) -> None:
    (home / ".mozilla").mkdir(parents=True)
    (home / ".config/chromium").mkdir(parents=True)
    nm.install(IDENTITY, HOST, found(home))
    moved = Path("/home/u/src/moltrex/.venv/bin/moltrex-nmhost")
    assert set(states(nm.check(IDENTITY, moved, found(home))).values()) >= {State.OUTDATED}
    nm.install(IDENTITY, moved, found(home))
    assert set(states(nm.check(IDENTITY, moved, found(home))).values()) == {
        State.READY, State.NO_BROWSER,
    }  # fmt: skip


def test_check_changes_nothing(home: Path) -> None:
    (home / ".mozilla").mkdir(parents=True)
    assert states(nm.check(IDENTITY, HOST, found(home)))["firefox"] is State.MISSING
    assert not (home / ".mozilla/native-messaging-hosts").exists()


def test_a_browser_that_cant_be_written_is_reported_not_raised(home: Path) -> None:
    (home / ".config/chromium").mkdir(parents=True)
    (home / ".config/chromium").chmod(0o500)
    try:
        assert states(nm.install(IDENTITY, HOST, found(home)))["chromium"] is State.MISSING
    finally:
        (home / ".config/chromium").chmod(0o700)


def test_remove_takes_only_moltrexs_manifests(home: Path) -> None:
    (home / ".mozilla").mkdir(parents=True)
    nm.install(IDENTITY, HOST, found(home))
    other = home / ".mozilla/native-messaging-hosts/org.keepassxc.json"
    other.write_text("{}", encoding="utf-8")
    assert nm.remove(IDENTITY, found(home)) == [
        home / ".mozilla/native-messaging-hosts" / f"{IDENTITY.name}.json"
    ]
    assert other.exists()


def test_without_a_chromium_id_chromium_browsers_get_nothing(home: Path) -> None:
    (home / ".config/chromium").mkdir(parents=True)
    no_ids = nm.Identity(IDENTITY.name, IDENTITY.firefox_id, frozenset())
    assert states(nm.install(no_ids, HOST, found(home)))["chromium"] is State.MISSING
    assert not (home / ".config/chromium/NativeMessagingHosts").exists()


def test_the_pinned_chromium_id_comes_from_the_committed_key() -> None:
    """Chromium derives an unpacked extension's id from its manifest `key`: the first 32 hex
    digits of the key's SHA-256, written with the letters a-p (D18)."""
    der = base64.b64decode((REPO / "extension/chromium-dev-key.txt").read_text(encoding="utf-8"))
    digest = hashlib.sha256(der).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) in CHROMIUM_EXTENSION_IDS


def test_the_extension_and_the_app_agree_on_who_is_who() -> None:
    """The extension reads its ids from extension/identity.json; the host and these manifests
    from moltrex.nmhost. A mismatch would only show as "host not found" in the browser."""
    identity = json.loads((REPO / "extension/identity.json").read_text(encoding="utf-8"))
    assert identity["host"] == IDENTITY.name
    assert identity["gecko_id"] == IDENTITY.firefox_id
    assert (REPO / "extension" / identity["chromium_key_file"]).is_file()


def test_the_host_command_is_found_beside_this_python() -> None:
    host = nm.host_executable()
    assert host is not None and host.name == "moltrex-nmhost" and os.access(host, os.X_OK)


def test_two_writers_at_once_both_end_ready(home: Path) -> None:
    """The start's set-up thread and Settings → Browser's check can write together (D68).
    With one shared temporary name, the second rename failed and reported the browser as
    unreachable."""
    (home / ".mozilla" / "firefox").mkdir(parents=True)
    (home / ".config" / "google-chrome").mkdir(parents=True)
    results: list[list[nm.Status]] = []
    start = threading.Barrier(8)

    def write() -> None:
        start.wait()
        for _ in range(20):
            path = home / ".mozilla/native-messaging-hosts/io.github.darkcodegd.moltrex.json"
            path.unlink(missing_ok=True)  # missing again: every round writes
            results.append(nm.install(IDENTITY, HOST, found(home)))

    threads = [threading.Thread(target=write) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(states(r)["firefox"] is State.READY for r in results)
    hosts = home / ".mozilla" / "native-messaging-hosts"
    assert [p.name for p in hosts.iterdir()] == [
        "io.github.darkcodegd.moltrex.json"
    ]  # no leftovers
    assert stat.S_IMODE((hosts / "io.github.darkcodegd.moltrex.json").stat().st_mode) == 0o644
