# SPDX-License-Identifier: GPL-3.0-or-later
"""The local socket's wire format and messages (D35): strict about everything untrusted."""

from __future__ import annotations

import contextlib
import json
import random
import struct

import pytest

from moltrex.ipc import protocol
from moltrex.ipc.framing import MAX_MESSAGE, ProtocolError, decode, encode


def test_a_frame_is_a_little_endian_length_then_json() -> None:
    frame = encode({"v": 1, "type": "ping"})
    (length,) = struct.unpack("<I", frame[:4])  # native messaging's layout
    assert length == len(frame) - 4
    assert json.loads(frame[4:]) == {"v": 1, "type": "ping"}


def test_unicode_survives_the_round_trip() -> None:
    message = {"v": 1, "type": "open", "urls": ["https://例え.jp/ファイル.zip"]}
    assert decode(encode(message)[4:]) == message


def test_a_message_over_the_limit_is_refused() -> None:
    with pytest.raises(ProtocolError, match="too large"):
        encode({"v": 1, "pad": "x" * MAX_MESSAGE})


@pytest.mark.parametrize(
    "body",
    [
        b"[1, 2]",  # not an object
        b'"text"',
        b"{",  # broken
        b"\xff\xfe",  # not UTF-8
        b'{"v": NaN}',  # not JSON, though Python would take it
        b'{"v": Infinity}',
        b'{"v": 1, "v": 2}',  # which one would the browser's side have meant?
        b"[" * 100_000 + b"]" * 100_000,  # nesting deep enough to blow the stack
    ],
)
def test_malformed_bodies_are_protocol_errors(body: bytes) -> None:
    with pytest.raises(ProtocolError):
        decode(body)


@pytest.mark.parametrize("number", ["9" * 5000, "1e999", "-1e999"])
def test_a_number_too_large_to_hold_is_a_protocol_error(number: str) -> None:
    with pytest.raises(ProtocolError):
        decode(b'{"v": 1, "type": "ping", "n": ' + number.encode() + b"}")


def test_half_a_character_goes_out_as_a_question_mark() -> None:
    """A lone surrogate, as in a file name with broken bytes: the reply still gets sent."""
    assert decode(encode({"name": "a\ud83d.iso"})[4:]) == {"name": "a?.iso"}


def test_random_bytes_never_escape_as_anything_but_protocol_errors() -> None:
    rng = random.Random(35)  # D35
    for _ in range(3000):
        body = rng.randbytes(rng.randrange(0, 64))
        with contextlib.suppress(ProtocolError):  # anything else escaping fails the test
            decode(body)


@pytest.mark.parametrize(
    ("message", "parsed"),
    [
        ({"v": 1, "type": "ping"}, protocol.Ping()),
        ({"v": 1, "type": "show", "extra": "ignored"}, protocol.Show()),
        ({"v": 1, "type": "show", "activation_token": None}, protocol.Show()),
        (
            {"v": 1, "type": "show", "activation_token": "a1b2-C3_d4.e5:f6/~!"},
            protocol.Show("a1b2-C3_d4.e5:f6/~!"),
        ),
        ({"v": 1, "type": "show", "activation_token": "x" * 256}, protocol.Show("x" * 256)),
        (
            {"v": 1, "type": "open", "urls": [" https://a.test/x ", "https://b.test/y"]},
            protocol.Open(("https://a.test/x", "https://b.test/y")),
        ),
    ],
)
def test_valid_requests(message: dict[str, object], parsed: protocol.Request) -> None:
    assert protocol.parse(message) == parsed


@pytest.mark.parametrize(
    ("message", "complaint"),
    [
        ({"type": "ping"}, "version"),
        ({"v": "1", "type": "ping"}, "version"),
        ({"v": True, "type": "ping"}, "version"),  # a bool is an int in Python, not here
        ({"v": 2, "type": "ping"}, "version 2"),
        ({"v": 1, "type": "format_disk"}, "unknown message type"),
        ({"v": 1}, "unknown message type"),
        ({"v": 1, "type": "open"}, "non-empty list"),
        ({"v": 1, "type": "open", "urls": []}, "non-empty list"),
        ({"v": 1, "type": "open", "urls": "https://a.test"}, "non-empty list"),
        ({"v": 1, "type": "open", "urls": [42]}, "non-empty string"),
        ({"v": 1, "type": "open", "urls": ["  "]}, "non-empty string"),
        ({"v": 1, "type": "open", "urls": ["https://a.test/" + "x" * 70_000]}, "too long"),
        ({"v": 1, "type": "open", "urls": ["https://a.test/"] * 1001}, "too many"),
        # The token lands in the environment: nothing but a short run of visible characters.
        ({"v": 1, "type": "show", "activation_token": 7}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": ""}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "x" * 257}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "two words"}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "a\nLD_PRELOAD"}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "a=b"}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "t\u00e9"}, "activation_token"),
        ({"v": 1, "type": "show", "activation_token": "\x7f"}, "activation_token"),
    ],
)
def test_invalid_requests_say_why(message: dict[str, object], complaint: str) -> None:
    with pytest.raises(ProtocolError, match=complaint):
        protocol.parse(message)
