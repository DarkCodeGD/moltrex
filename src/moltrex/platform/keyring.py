# SPDX-License-Identifier: GPL-3.0-or-later
"""Site logins the user asked Moltrex to remember, kept in the system keyring (D52, D33).

The keyring is the desktop's Secret Service (`org.freedesktop.secrets`): KWallet on Plasma,
GNOME Keyring elsewhere. One item per site, in the default collection:

* attributes (stored in clear, used to find it): `xdg:schema` = `io.github.moltrex.SiteLogin`,
  `site` = the origin that asked ("https://files.example.com"), `username`
* the secret: the password
* the label people see in their wallet manager: "Moltrex: files.example.com"

Moltrex itself never writes a password anywhere else (golden rule 4). Secrets travel over the
session bus with the protocol's "plain" algorithm: only the user's own processes can read that
bus, and they could ask the keyring directly anyway. If the collection is locked, the desktop's
own unlock prompt opens and the call waits for it, so callers run this off the GUI thread.
Every call opens its own short connection; logins are asked for rarely.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

from jeepney import DBusAddress, Message, MessageType, new_method_call
from jeepney.bus_messages import MatchRule, message_bus
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import DBusErrorResponse, unwrap_msg

from moltrex.core.job import SiteLogin

log = logging.getLogger(__name__)

SCHEMA = "io.github.moltrex.SiteLogin"
BUS_NAME = "org.freedesktop.secrets"
SERVICE = DBusAddress(
    "/org/freedesktop/secrets", bus_name=BUS_NAME, interface="org.freedesktop.Secret.Service"
)
DEFAULT_COLLECTION = "/org/freedesktop/secrets/aliases/default"
CALL_TIMEOUT = 10.0
PROMPT_TIMEOUT = 300.0  # the user is typing their wallet password
NO_PROMPT = "/"
_ITEM = "org.freedesktop.Secret.Item"


class Connection(Protocol):
    """The part of jeepney's blocking connection we use (tests pass a fake)."""

    def send_and_get_reply(self, message: Message, *, timeout: float | None = None) -> Message: ...

    def filter(self, rule: MatchRule, *, bufsize: int = 1) -> Any: ...

    def recv_until_filtered(self, queue: Any, *, timeout: float | None = None) -> Message: ...

    def close(self) -> None: ...


class KeyringError(Exception):
    """The keyring couldn't be reached, or refused (a dismissed unlock prompt, say)."""


def _session_bus() -> Connection:
    return open_dbus_connection(bus="SESSION")


class Keyring:
    """Find, save and forget one login per site. Blocking; never call on the GUI thread."""

    def __init__(self, connect: Callable[[], Connection] = _session_bus) -> None:
        self._connect = connect

    def find(self, site: str) -> SiteLogin | None:
        """The remembered login for `site`, or None (none saved, or no keyring)."""
        try:
            with _Session(self._connect()) as s:
                items = s.search(site)
                if not items:
                    return None
                item = items[0]
                s.unlock([item])
                username = s.attributes(item).get("username", "")
                password = s.secret(item)
        except KeyringError as exc:
            log.info("No remembered login (keyring: %s)", exc)
            return None
        return SiteLogin(site, username, password)

    def save(self, login: SiteLogin) -> None:
        """Remember `login` for its site, replacing what was there. Raises KeyringError."""
        with _Session(self._connect()) as s:
            for old in s.search(login.site):  # one per site, whatever the username was
                s.delete(old)
            s.create(login)
        log.info("Remembered a login for %s", login.site)

    def forget(self, site: str) -> None:
        """Delete the login for `site`, if any. Raises KeyringError."""
        with _Session(self._connect()) as s:
            for item in s.search(site):
                s.delete(item)


class _Session:
    """One connection and one Secret Service session, closed on exit."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self.path = ""

    def __enter__(self) -> _Session:
        try:
            _, self.path = self.call(SERVICE, "OpenSession", "sv", ("plain", ("s", "")))
        except BaseException:
            self.conn.close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self.conn.close()  # the service closes our session with the connection

    def call(
        self, where: DBusAddress, member: str, sig: str = "", body: tuple[Any, ...] = ()
    ) -> Any:
        return self.send(new_method_call(where, member, sig, body), member)

    def send(self, message: Message, what: str) -> Any:
        try:
            return unwrap_msg(self.conn.send_and_get_reply(message, timeout=CALL_TIMEOUT))
        except DBusErrorResponse as exc:
            raise KeyringError(f"{what}: {exc.name}") from None
        except (OSError, TimeoutError) as exc:
            raise KeyringError(f"{what}: {exc}") from None

    def search(self, site: str) -> list[str]:
        unlocked, locked = self.call(
            SERVICE, "SearchItems", "a{ss}", ({"xdg:schema": SCHEMA, "site": site},)
        )
        return [*unlocked, *locked]

    def unlock(self, paths: list[str]) -> None:
        _, prompt = self.call(SERVICE, "Unlock", "ao", (paths,))
        self.prompt(prompt)

    def attributes(self, item: str) -> dict[str, str]:
        props = DBusAddress(item, bus_name=BUS_NAME, interface="org.freedesktop.DBus.Properties")
        (_, value) = self.call(props, "Get", "ss", (_ITEM, "Attributes"))[0]
        return dict(value)

    def secret(self, item: str) -> str:
        (secrets,) = self.call(SERVICE, "GetSecrets", "aoo", ([item], self.path))
        _, _, value, _ = secrets[item]
        return bytes(value).decode("utf-8")

    def create(self, login: SiteLogin) -> None:
        collection = DBusAddress(
            DEFAULT_COLLECTION, bus_name=BUS_NAME, interface="org.freedesktop.Secret.Collection"
        )
        self.unlock([DEFAULT_COLLECTION])
        host = urlsplit(login.site).netloc or login.site
        properties = {
            f"{_ITEM}.Label": ("s", f"Moltrex: {host}"),
            f"{_ITEM}.Attributes": (
                "a{ss}",
                {"xdg:schema": SCHEMA, "site": login.site, "username": login.username},
            ),
        }
        secret = (self.path, b"", login.password.encode("utf-8"), "text/plain; charset=utf8")
        _, prompt = self.call(
            collection, "CreateItem", "a{sv}(oayays)b", (properties, secret, True)
        )
        self.prompt(prompt)

    def delete(self, item: str) -> None:
        (prompt,) = self.call(DBusAddress(item, bus_name=BUS_NAME, interface=_ITEM), "Delete")
        self.prompt(prompt)

    def prompt(self, path: str) -> None:
        """Show the desktop's prompt (unlocking the wallet, say) and wait for the answer."""
        if path == NO_PROMPT:
            return
        rule = MatchRule(
            type="signal",
            interface="org.freedesktop.Secret.Prompt",
            member="Completed",
            path=path,
        )
        self.send(message_bus.AddMatch(rule), "AddMatch")
        prompt = DBusAddress(path, bus_name=BUS_NAME, interface="org.freedesktop.Secret.Prompt")
        try:
            with self.conn.filter(rule) as queue:
                self.call(prompt, "Prompt", "s", ("",))
                done = self.conn.recv_until_filtered(queue, timeout=PROMPT_TIMEOUT)
        except (OSError, TimeoutError) as exc:
            raise KeyringError(f"prompt: {exc}") from None
        if done.header.message_type is not MessageType.signal or done.body[0]:
            raise KeyringError("the keyring stayed locked")
