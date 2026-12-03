# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeping the computer from going to sleep while downloads run (D50; golden rule 8).

Asks the desktop through the XDG portal, `org.freedesktop.portal.Inhibit`, with the
**Suspend** flag only: the desktop won't suspend on its own, but the screen still dims and
locks, and a suspend the user asks for (the lid, the menu) still happens. On KDE the portal
hands it to PowerDevil, so the battery applet lists "Moltrex: Downloading files".

The inhibition belongs to our D-Bus connection: `release()` closes the portal's request and
then the connection, and if Moltrex crashes, the bus drops the connection and the desktop lets
go on its own. Nothing can stay stuck.

Calls block (a few milliseconds; seconds at most when the portal first starts), so the owner
runs them off the GUI thread (ui/awake.py). The jeepney library sends them: Qt's own D-Bus
module can't send the portal's unsigned flags from Python.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Protocol

from jeepney import DBusAddress, Message, new_method_call
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import DBusErrorResponse, unwrap_msg

log = logging.getLogger(__name__)

PORTAL = DBusAddress(
    "/org/freedesktop/portal/desktop",
    bus_name="org.freedesktop.portal.Desktop",
    interface="org.freedesktop.portal.Inhibit",
)
SUSPEND = 4  # the portal's flags: 1 logout, 2 user switch, 4 suspend, 8 idle (screen)
TIMEOUT = 5.0  # seconds: the portal may be starting up the first time it's asked


class Connection(Protocol):
    """The part of jeepney's blocking connection we use (tests pass a fake)."""

    def send_and_get_reply(self, message: Message, *, timeout: float | None = None) -> Message: ...

    def close(self) -> None: ...


def _session_bus() -> Connection:
    return open_dbus_connection(bus="SESSION")


class SleepInhibitor:
    """Holds at most one "don't suspend" request at a time. Not thread-safe: one thread uses
    it (the owner's worker)."""

    def __init__(self, connect: Callable[[], Connection] = _session_bus) -> None:
        self._connect = connect
        self._conn: Connection | None = None
        self._request = ""  # the portal's handle for our request
        self._warned = False

    @property
    def held(self) -> bool:
        return self._conn is not None

    def hold(self, reason: str) -> bool:
        """Ask the desktop not to suspend. True if it agreed (or already had); False where
        there's no portal to ask, which is logged once and otherwise harmless."""
        if self._conn is not None:
            return True
        if not sys.platform.startswith("linux"):
            return False  # Windows gets its own way with the Windows release (D15)
        conn: Connection | None = None
        try:
            conn = self._connect()
            call = new_method_call(
                PORTAL, "Inhibit", "sua{sv}", ("", SUSPEND, {"reason": ("s", reason)})
            )
            (handle,) = unwrap_msg(conn.send_and_get_reply(call, timeout=TIMEOUT))
        except (OSError, KeyError, ValueError, TimeoutError, DBusErrorResponse) as exc:
            if conn is not None:
                conn.close()
            if not self._warned:
                self._warned = True
                log.warning("Can't keep the computer awake (no desktop portal?): %s", exc)
            return False
        self._conn, self._request = conn, str(handle)
        log.info("Keeping the computer awake: %s", reason)
        return True

    def release(self) -> None:
        """Let the desktop suspend again. Harmless when nothing is held."""
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            request = DBusAddress(
                self._request,
                bus_name=PORTAL.bus_name,
                interface="org.freedesktop.portal.Request",
            )
            unwrap_msg(conn.send_and_get_reply(new_method_call(request, "Close"), timeout=TIMEOUT))
        except (OSError, TimeoutError, DBusErrorResponse) as exc:
            log.debug("closing the inhibit request: %s (the disconnect ends it anyway)", exc)
        finally:
            conn.close()  # ends the inhibition even if Close failed
            log.info("The computer may sleep again.")
