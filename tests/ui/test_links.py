# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding links in pasted or dropped text (the Add dialog, drag & drop)."""

from __future__ import annotations

import pytest

from moltrex.ui.links import LinkScan, scan_links


def test_one_link_per_line_in_order() -> None:
    text = "https://a.test/1.iso\n  http://b.test/2.zip  \n\nftp://c.test/3\n"
    assert scan_links(text) == LinkScan(
        ("https://a.test/1.iso", "http://b.test/2.zip", "ftp://c.test/3"), 0
    )


def test_links_inside_a_chat_message_and_lines_without_any() -> None:
    text = "here you go: https://a.test/x.iso (the new one)\nthanks!\n   \nhttps://b.test/y"
    assert scan_links(text) == LinkScan(("https://a.test/x.iso", "https://b.test/y"), 1)


def test_several_links_on_one_line() -> None:
    assert scan_links("https://a.test/1, https://b.test/2").links == (
        "https://a.test/1",
        "https://b.test/2",
    )


def test_each_link_once_even_when_pasted_twice() -> None:
    assert scan_links("https://a.test/1 https://a.test/1\nhttps://a.test/1").links == (
        "https://a.test/1",
    )


@pytest.mark.parametrize(
    ("token", "link"),
    [
        ("<https://a.test/x>", "https://a.test/x"),
        ('"https://a.test/x",', "https://a.test/x"),
        ("(https://a.test/x).", "https://a.test/x"),
        ("https://a.test/x?", "https://a.test/x"),
        ("https://en.wikipedia.org/wiki/Lava_(rock)", "https://en.wikipedia.org/wiki/Lava_(rock)"),
        ("[https://a.test/x]", "https://a.test/x"),
        ("{https://a.test/x}", "https://a.test/x"),
        ("magnet:?xt=urn:btih:abc", "magnet:?xt=urn:btih:abc"),
        ("MAGNET:?xt=urn:btih:abc", "MAGNET:?xt=urn:btih:abc"),
        ("HTTPS://A.TEST/X", "HTTPS://A.TEST/X"),  # kept exactly as written
        ("ed2k://|file|x|", "ed2k://|file|x|"),
        ("fake://h/one.bin", "fake://h/one.bin"),  # the core decides which schemes it fetches
    ],
)
def test_the_wrapping_around_a_link_comes_off(token: str, link: str) -> None:
    assert scan_links(token).links == (link,)


@pytest.mark.parametrize(
    "token",
    [
        "file:///home/me/x.iso",  # already on this computer
        "file://nas/share/x.iso",  # a file share is no download either
        "FILE://nas/share/x.iso",
        "example.com/x.iso",  # no scheme: a guess, and guessing is how wrong files get fetched
        "//a.test/x.iso",  # a host but no scheme
        "https://",
        "https:/a.test/x",
        "mailto:me@a.test",
        "magnet:nothing",  # a magnet link without its ?xt=
        "1://a.test",
        "ünï://a.test",
        "http://[::1",  # urlsplit refuses it
        "just words",
        ".,;",
    ],
)
def test_things_that_arent_links(token: str) -> None:
    assert scan_links(token) == LinkScan((), 1)


def test_nothing_at_all() -> None:
    assert scan_links("") == LinkScan((), 0)
    assert scan_links(" \n\t\n") == LinkScan((), 0)
