# SPDX-License-Identifier: GPL-3.0-or-later
"""Malformed messages for the protocol tests (golden rule 5): real ones, broken on purpose.

Random bytes rarely get past the first check. These start from every example in
docs/PROTOCOL.md and go wrong in one to three places, so they reach every check behind it.
Seeded, so a failure can be run again."""

from __future__ import annotations

import copy
import json
import random
import struct
from typing import Any

from moltrex.ipc.framing import MAX_MESSAGE

#: Values that have broken parsers before, ours included.
JUNK: tuple[Any, ...] = (
    None, True, False, 0, -1, 1, 2**31, 2**53, 2**63, 2**64, 10**30, 0.5, -0.0, 1e308,
    "", " ", "\0", "a\0b", "\ud83d", "\udcff", "\u202e", "x" * 70_000, "é" * 300, "{}", "null",
    "http://", "http://[", "http://a:99999999/", "https://\0/", "javascript:alert(1)",
    "file:///etc/passwd", "../../../etc/passwd", "/dev/stdin", "%s%n", "CON", "a=b; c\r\nX: y",
    [], {}, [[]], [None], {"": ""}, {"v": 1}, ["x"] * 2000,
)  # fmt: skip

#: JSON that Python's `json.dumps` won't write, put in by text.
RAW = ("9" * 5000, "-" + "9" * 400, "1e999", "-1e999", "NaN", "Infinity", "1E-999", "[" * 3000)


def broken(rng: random.Random, examples: list[dict[str, Any]]) -> bytes:
    """One message body: an example gone wrong."""
    message = copy.deepcopy(rng.choice(examples))
    for _ in range(rng.randint(1, 3)):
        _break(rng, message)
    body = json.dumps(message)
    while '"\\u0000raw' in body:
        body = body.replace('"\\u0000raw"', rng.choice(RAW), 1)
    data = body.encode("ascii")
    match rng.randrange(12):
        case 0:  # cut short
            return data[: rng.randrange(len(data) + 1)]
        case 1:  # a few bytes flipped
            flipped = bytearray(data)
            for _ in range(rng.randint(1, 4)):
                flipped[rng.randrange(len(flipped))] = rng.randrange(256)
            return bytes(flipped)
        case 2:  # the same key twice
            return data.replace(b"{", b'{"v": 1, "type": "ping", ', 1)
        case _:
            return data


def broken_frame(rng: random.Random, body: bytes) -> bytes:
    """`body` in a frame whose length is usually right, and sometimes a lie."""
    length = len(body)
    if rng.random() < 0.1:
        length = rng.choice([0, length + 1, max(0, length - 1), MAX_MESSAGE + 1, 2**32 - 1])
    return struct.pack("<I", length) + body


def _break(rng: random.Random, message: dict[str, Any]) -> None:
    """Change one place, at any depth: replace it, drop it, or add something."""
    spots: list[tuple[Any, Any]] = []

    def walk(node: Any) -> None:
        for key in list(node) if isinstance(node, dict) else range(len(node)):
            spots.append((node, key))
            if isinstance(node[key], dict | list):
                walk(node[key])

    walk(message)
    if not spots:
        return
    node, key = rng.choice(spots)
    roll = rng.random()
    if roll < 0.15:
        del node[key]
    elif roll < 0.25 and isinstance(node, dict):
        node[rng.choice(["", "\0", "__proto__", "\ud83d", "x" * 300])] = copy.deepcopy(
            rng.choice(JUNK)
        )
    elif roll < 0.4:
        node[key] = "\0raw"
    else:
        node[key] = copy.deepcopy(rng.choice(JUNK))
