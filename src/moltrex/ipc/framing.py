# SPDX-License-Identifier: GPL-3.0-or-later
"""How messages travel over the local socket: a 4-byte little-endian length, then that many
bytes of UTF-8 JSON holding one object (D35).

It's the browsers' native-messaging framing on purpose: Phase 3's `moltrex-nmhost` stub sits
between the browser and the app and can pass frames through untouched. Everything on the wire
is untrusted (golden rule 5), so reading is strict: a size cap checked *before* reading the
body, no NaN or Infinity, no duplicate keys, and the top level must be an object.
"""

from __future__ import annotations

import json
import math
import socket
import struct
from collections.abc import Callable, Mapping
from typing import Any, BinaryIO

#: Native messaging caps app -> browser messages at 1 MB; the same cap both ways keeps one rule.
MAX_MESSAGE = 1024 * 1024
_HEADER = struct.Struct("<I")


class ProtocolError(Exception):
    """A frame or message that breaks the rules. The text is safe to send back as a reply.

    `code` is the error reply's code (docs/PROTOCOL.md, "error"), `field` the rule a
    `set_rules` broke, and `re` the id of the request it answers, once known."""

    def __init__(
        self, message: str, *, code: str = "bad_request", field: str | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.re: int | None = None


def encode(message: Mapping[str, object]) -> bytes:
    text = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
    # "replace": half a character (an odd file name, or a bad message quoted back) goes out as
    # "?", since a reply that can't be written would be worse
    body = text.encode("utf-8", errors="replace")
    if len(body) > MAX_MESSAGE:
        raise ProtocolError(f"message too large ({len(body)} bytes; the limit is {MAX_MESSAGE})")
    return _HEADER.pack(len(body)) + body


def decode(body: bytes) -> dict[str, Any]:
    """One message body -> a dict, or ProtocolError."""
    try:
        value = json.loads(
            body.decode("utf-8"),
            parse_constant=_no_constants,
            parse_float=_finite,
            object_pairs_hook=_no_duplicates,
        )
    except (ValueError, RecursionError) as exc:  # ValueError: also a number of 4300+ digits
        raise ProtocolError(f"not valid JSON: {type(exc).__name__}") from None
    if not isinstance(value, dict):
        raise ProtocolError("a message must be a JSON object")
    return value  # pyright: ignore[reportUnknownVariableType]


def send(sock: socket.socket, message: Mapping[str, object]) -> None:
    sock.sendall(encode(message))


def receive(sock: socket.socket) -> dict[str, Any] | None:
    """The next message, or None if the peer closed the connection between messages."""
    body = read_frame(sock.recv)
    return None if body is None else decode(body)


def read_frame(read: Callable[[int], bytes]) -> bytes | None:
    """The next frame's body, undecoded, from `read` (a socket's recv, or a pipe's read). None
    if the stream ended between frames. The host stub relays frames as they came (D59)."""
    header = _receive_exactly(read, _HEADER.size, eof_ok=True)
    if header is None:
        return None
    (length,) = _HEADER.unpack(header)
    if length > MAX_MESSAGE:  # refused before reading a byte of it
        raise ProtocolError(f"message too large ({length} bytes; the limit is {MAX_MESSAGE})")
    body = _receive_exactly(read, length, eof_ok=False)
    assert body is not None  # noqa: S101 - eof_ok=False never returns None
    return body


def frame(body: bytes) -> bytes:
    """A body checked by `read_frame`, framed again to pass it on untouched."""
    return _HEADER.pack(len(body)) + body


def write_message(stream: BinaryIO, message: Mapping[str, object]) -> None:
    """Write one message to a pipe (the host's stdout) and flush it: the browser waits."""
    stream.write(encode(message))
    stream.flush()


def _receive_exactly(read: Callable[[int], bytes], size: int, *, eof_ok: bool) -> bytes | None:
    chunks: list[bytes] = []
    got = 0
    while got < size:
        chunk = read(min(size - got, 65536))
        if not chunk:
            if eof_ok and got == 0:
                return None
            raise ProtocolError("the connection closed in the middle of a message")
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def _no_constants(name: str) -> object:
    raise ProtocolError(f"{name} is not allowed")


def _finite(text: str) -> float:
    """`1e999` is valid JSON, and Python reads it as infinity, the same as `Infinity`."""
    number = float(text)
    if math.isinf(number):
        raise ProtocolError("a number is too large")
    return number


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError(f"duplicate key {key!r}")
        result[key] = value
    return result
