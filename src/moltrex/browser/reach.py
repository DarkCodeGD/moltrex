# SPDX-License-Identifier: GPL-3.0-or-later
"""Can each browser reach Moltrex? Settings → Browser's "Check browser connection" (D68).

    native_messaging.check  ──►  which browsers have run here, and their manifest's state
    native_messaging.install ─►  a missing or outdated manifest is written again, as at start
    BrowserSide.open_families ►  which extensions are talking to Moltrex right now

Checking also repairs, because a manifest gone missing (a browser installed since Moltrex
started, a cleaned-up home folder, a moved checkout) has only one fix, and it's the one every
start already applies (D60). Only browsers that have run on this account are reported, and
nothing is created for the others.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from moltrex.platform import native_messaging
from moltrex.platform.native_messaging import Browser, Identity, State

log = logging.getLogger(__name__)

_FIXABLE = (State.MISSING, State.OUTDATED)


@dataclass(frozen=True, slots=True)
class Reach:
    """One browser, after the check."""

    key: str  # native_messaging.Browser.key: "firefox", "brave"…
    name: str  # as people know it: "Firefox", "Brave"
    family: str  # "firefox" or "chromium": what a session's `hello` says
    state: State  # READY, or MISSING / OUTDATED when it couldn't be written
    repaired: bool  # it wasn't ready, and this check set it up
    connected: bool  # an extension of its family has a session open now


def check(
    identity: Identity,
    host: Path,
    open_families: Collection[str],
    found: Iterable[Browser] | None = None,
) -> list[Reach]:
    """Every browser that has run here, set up where it wasn't, with what's connected.

    `open_families` comes from the sessions: an extension says only "firefox" or "chromium",
    so with Chrome and Brave both open, both show as connected. That's honest enough: what
    the user wants to know is whether their browser can reach Moltrex at all."""
    browsers = list(native_messaging.browsers() if found is None else found)
    before = {s.browser.key: s.state for s in native_messaging.check(identity, host, browsers)}
    after = native_messaging.install(identity, host, browsers)
    reaches = [
        Reach(
            key=status.browser.key,
            name=status.browser.name,
            family=status.browser.family,
            state=status.state,
            repaired=before.get(status.browser.key) in _FIXABLE and status.state is State.READY,
            connected=status.browser.family in open_families,
        )
        for status in after
        if status.state is not State.NO_BROWSER
    ]
    for reach in reaches:  # install() has logged what it set up
        if reach.state is not State.READY:
            log.warning("%s still can't reach Moltrex: its manifest is %s", reach.name, reach.state)
    return reaches
