# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings → Browser's connection check (D68): every browser that has run here, set up where
it wasn't, with which extensions are talking to Moltrex now."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from moltrex.browser import reach
from moltrex.nmhost import IDENTITY
from moltrex.platform import native_messaging as nm
from moltrex.platform.native_messaging import State

pytestmark = pytest.mark.linux  # the Linux folders, as test_native_messaging

HOST = Path("/opt/moltrex/bin/moltrex-nmhost")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".mozilla" / "firefox").mkdir(parents=True)  # Firefox and Brave have run here
    (home / ".config" / "BraveSoftware" / "Brave-Browser").mkdir(parents=True)
    return home


def found(home: Path) -> list[nm.Browser]:
    return nm.browsers(home, home / ".config")


def by_key(reaches: list[reach.Reach]) -> dict[str, reach.Reach]:
    return {r.key: r for r in reaches}


def test_only_browsers_that_ran_here_are_reported(home: Path) -> None:
    reaches = reach.check(IDENTITY, HOST, set(), found(home))
    assert [(r.name, r.family) for r in reaches] == [("Firefox", "firefox"), ("Brave", "chromium")]
    assert not (home / ".config" / "google-chrome").exists()  # nothing made for the others


def test_a_missing_manifest_is_set_up_and_says_so(home: Path) -> None:
    first = by_key(reach.check(IDENTITY, HOST, set(), found(home)))
    assert first["firefox"].state is State.READY
    assert first["firefox"].repaired  # it had none
    again = by_key(reach.check(IDENTITY, HOST, set(), found(home)))
    assert not again["firefox"].repaired  # already right: nothing to do


def test_an_outdated_manifest_is_repaired(home: Path) -> None:
    reach.check(IDENTITY, HOST, set(), found(home))
    moved = Path("/elsewhere/moltrex-nmhost")  # a moved checkout
    result = by_key(reach.check(IDENTITY, moved, set(), found(home)))
    assert result["brave"].repaired
    assert result["brave"].state is State.READY


def test_connected_follows_the_open_sessions_by_family(home: Path) -> None:
    result = by_key(reach.check(IDENTITY, HOST, {"chromium"}, found(home)))
    assert result["brave"].connected
    assert not result["firefox"].connected


# getattr: this line runs while collecting, before the `linux` mark skips the module on Windows,
# which has no geteuid.
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root writes anywhere")
def test_a_manifest_that_cant_be_written_stays_missing(home: Path) -> None:
    hosts = home / ".mozilla" / "native-messaging-hosts"
    hosts.mkdir()
    hosts.chmod(0o500)  # read-only: the write fails
    try:
        result = by_key(reach.check(IDENTITY, HOST, set(), found(home)))
    finally:
        hosts.chmod(0o700)
    assert result["firefox"].state is State.MISSING
    assert not result["firefox"].repaired
    assert result["brave"].state is State.READY  # one browser's trouble isn't another's
