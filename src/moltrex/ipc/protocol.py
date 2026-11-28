# SPDX-License-Identifier: GPL-3.0-or-later
"""The messages the app's local socket understands (D35), version 1.

Every request and reply is a JSON object with the protocol version `v` and a `type`:

    request                                          reply
    {"v": 1, "type": "ping"}                         {"v": 1, "type": "pong", "app": "moltrex",
                                                      "version": "0.1.0"}
    {"v": 1, "type": "show"}                         {"v": 1, "type": "shown"}
    {"v": 1, "type": "show", "activation_token": "…"}
    {"v": 1, "type": "open", "urls": ["https://…"]}  {"v": 1, "type": "opened",
                                                      "added": ["<job id>"],
                                                      "failed": [{"url": …, "message": …}]}
    anything malformed                               {"v": 1, "type": "error", "message": …}

`show` brings the window to the front (a second launch with no URLs). On Wayland a running app
may only take the focus with an activation token: the launcher gives one to the *second* launch
(`XDG_ACTIVATION_TOKEN`), which passes it on here. `open` adds downloads
(a second launch with URLs, and later the browser bridge). Phase 3's `docs/PROTOCOL.md`
extends this envelope with the browser's messages instead of replacing it. Requests are
untrusted (golden rule 5): unknown fields are ignored, but every known one is checked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeGuard

from moltrex.ipc.framing import ProtocolError

VERSION = 1
MAX_URLS = 1000  # one request; a bigger paste can be sent in batches
MAX_URL_LENGTH = 64 * 1024  # signed CDN links run to a few KB; this is generous
MAX_TOKEN_LENGTH = 256  # compositors use UUID-sized tokens; anything longer isn't one


@dataclass(frozen=True, slots=True)
class Ping:
    pass


@dataclass(frozen=True, slots=True)
class Show:
    activation_token: str = ""  # "" = none: the window still comes forward where allowed


@dataclass(frozen=True, slots=True)
class Open:
    urls: tuple[str, ...]


Request = Ping | Show | Open


def parse(message: dict[str, Any]) -> Request:
    """A decoded message -> a request, or ProtocolError with a plain reason."""
    version = message.get("v")
    if type(version) is not int:
        raise ProtocolError('missing protocol version "v"')
    if version != VERSION:
        raise ProtocolError(f"protocol version {version} isn't supported (this Moltrex speaks 1)")
    match message.get("type"):
        case "ping":
            return Ping()
        case "show":
            return Show(_token(message.get("activation_token")))
        case "open":
            return Open(_urls(message.get("urls")))
        case other:
            raise ProtocolError(f"unknown message type {other!r}")


def _urls(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ProtocolError('"urls" must be a non-empty list')
    items: list[object] = list(value)  # pyright: ignore[reportUnknownArgumentType]
    if len(items) > MAX_URLS:
        raise ProtocolError(f"too many URLs in one message (the limit is {MAX_URLS})")
    urls: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ProtocolError("every URL must be a non-empty string")
        if len(item) > MAX_URL_LENGTH:
            raise ProtocolError(f"a URL is too long (the limit is {MAX_URL_LENGTH} characters)")
        urls.append(item.strip())
    return tuple(urls)


def valid_token(value: object) -> TypeGuard[str]:
    """An activation token is opaque, but it goes into the environment, so only short runs of
    visible ASCII are accepted: no spaces, no control characters, no "=" tricks."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_TOKEN_LENGTH
        and all("!" <= c <= "~" and c != "=" for c in value)
    )


def _token(value: object) -> str:
    if value is None:
        return ""
    if not valid_token(value):
        raise ProtocolError('"activation_token" must be a short string of visible characters')
    return value


def reply(kind: str, **fields: object) -> dict[str, object]:
    return {"v": VERSION, "type": kind, **fields}


def error(message: str) -> dict[str, object]:
    return reply("error", message=message)
