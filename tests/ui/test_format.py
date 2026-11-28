# SPDX-License-Identifier: GPL-3.0-or-later
"""The UI's words for numbers and names (docs/DESIGN.md, "Words")."""

from __future__ import annotations

from pathlib import Path

import pytest

from moltrex.ui import format as fmt

KB, MB, GB = 1024, 1024**2, 1024**3


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (None, ""),
        (-5, "0 B"),
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.00 KB"),
        (int(11.6 * MB), "11.6 MB"),
        (412 * MB, "412 MB"),
        (int(2.4 * GB), "2.40 GB"),
        (1010 * MB, "0.99 GB"),  # never "1010 MB"
        (5 * 1024 * GB, "5.00 TB"),
        (2000 * 1024 * GB, "2000 TB"),  # the biggest unit just keeps counting
    ],
)
def test_sizes_read_like_people_say_them(n: int | None, text: str) -> None:
    assert fmt.size(n) == text


def test_a_stalled_speed_says_nothing() -> None:
    assert fmt.speed(0) == ""
    assert fmt.speed(0.5) == ""
    assert fmt.speed(18.4 * MB) == "18.4 MB/s"


def test_done_of_total() -> None:
    assert fmt.done_of(int(1.49 * GB), int(2.4 * GB)) == "1.49 GB of 2.40 GB"
    assert fmt.done_of(5 * MB, None) == "5.00 MB"


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (None, ""),
        (-1, ""),
        (0.2, "1 s"),  # never "0 s" while something is still left
        (50, "50 s"),
        (59.4, "59 s"),
        (240, "4 min"),
        (3600, "1 h"),
        (3900, "1 h 5 min"),
        (86_400, "over a day"),
    ],
)
def test_time_left_is_short_and_calm(seconds: float | None, text: str) -> None:
    assert fmt.eta(seconds) == text


def test_percent_never_says_100_before_the_end() -> None:
    assert fmt.percent(None) == ""
    assert fmt.percent(0.997) == "99%"
    assert fmt.percent(1.0) == "100%"
    assert fmt.percent(1.7) == "100%"
    assert fmt.percent(-0.2) == "0%"


def test_a_download_is_named_by_its_file_then_its_link() -> None:
    assert fmt.display_name("kde.iso", "https://a.test/x") == "kde.iso"
    assert fmt.display_name(None, "https://a.test/dir/My%20File.pdf?x=1") == "My File.pdf"
    assert fmt.display_name(None, "https://a.test/") == "a.test"
    assert fmt.display_name(None, "weird") == "weird"


def test_host() -> None:
    assert fmt.host("https://download.kde.org/a.iso") == "download.kde.org"
    assert fmt.host("not a url") == ""


@pytest.mark.parametrize(
    ("name", "badge"),
    [
        ("Fedora.iso", "ISO"),
        ("photo.jpeg", "JPG"),
        ("Krita.AppImage", "APP"),
        ("archive.tar.zst", "ZST"),
        ("data.parquet", "PARQ"),  # four letters at most, so rows line up
        ("README", "FILE"),
        ("odd.n-a", "FILE"),
    ],
)
def test_type_badges(name: str, badge: str) -> None:
    assert fmt.type_badge(name) == badge


def test_folders_read_from_home() -> None:
    home = Path("/home/sam")
    assert fmt.folder("/home/sam/Downloads/Programs", home) == "~/Downloads/Programs"
    assert fmt.folder("/home/sam", home) == "~"
    assert fmt.folder("/home/samuel/x", home) == str(Path("/home/samuel/x"))  # not in home
    assert fmt.folder("/mnt/data", home) == str(Path("/mnt/data"))
    assert fmt.folder(Path.home() / "Downloads") == "~/Downloads"


def test_speed_limits() -> None:
    assert fmt.speed_limit(0) == "none"
    assert fmt.speed_limit(-5) == "none"
    assert fmt.speed_limit(512) == "512 KB/s"
    assert fmt.speed_limit(2048) == "2.00 MB/s"
