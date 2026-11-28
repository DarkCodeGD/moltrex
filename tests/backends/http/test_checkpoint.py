# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP checkpoint: round-trips, holds no secrets, and a damaged one means 'start over'."""

from __future__ import annotations

import pytest

from moltrex.backends.http.checkpoint import Checkpoint


def test_round_trip() -> None:
    cp = Checkpoint("big.iso.ab12cd34.part", 5_000_000_000, True, '"e"', "Tue", ((0, 10, 5),))
    assert Checkpoint.loads(cp.dumps()) == cp


def test_holds_no_url_cookies_or_credentials() -> None:
    raw = Checkpoint("f.part", 1, True, None, None, ((0, 1, 0),)).dumps().decode()
    for word in ("http", "cookie", "authorization", "token"):
        assert word not in raw.lower()


@pytest.mark.parametrize(
    "raw",
    [
        None,
        b"",
        b"not json",
        b'{"v": 99, "part": "x", "size": 1, "resumable": true, "segments": []}',
        b'{"v": 1, "part": "../../.bashrc", "size": 1, "resumable": true, "segments": []}',
        b'{"v": 1, "part": "/etc/passwd", "size": 1, "resumable": true, "segments": []}',
        b'{"v": 1, "part": "x", "size": 1, "resumable": true, "segments": [["a", 1, 0]]}',
        b'{"v": 1, "size": 1}',
    ],
)
def test_anything_odd_means_start_over(raw: bytes | None) -> None:
    assert Checkpoint.loads(raw) is None
