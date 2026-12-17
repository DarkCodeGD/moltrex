# SPDX-License-Identifier: GPL-3.0-or-later
"""Which link continues which download (D73): the size, the name and the site, weighed so that a
renamed copy still matches and a different file never does."""

from __future__ import annotations

import pytest

from moltrex.browser.pages import has_page, is_web_page, page_of
from moltrex.browser.refresh import matches, page_for
from moltrex.core.job import Job, RequestInfo
from moltrex.ipc.protocol import Download

PAGE = "https://lumen-linux.example/download"
OLD = "https://cdn.example/44/Lumen-44.iso?expires=1&signature=old"
NEW = "https://cdn2.example/44/Lumen-44.iso?expires=2&signature=new"
SIZE = 2_400_000_000


def job(url: str = OLD, **fields: object) -> Job:
    given: dict[str, object] = {
        "filename": "Lumen-44.iso",
        "size_total": SIZE,
        "request": RequestInfo(page=PAGE),
        **fields,
    }
    return Job.create(url, now=1.0, **given)


def link(url: str = NEW, **fields: object) -> Download:
    given: dict[str, object] = {
        "filename": "Lumen-44.iso",
        "size": SIZE,
        "page_url": PAGE,
        **fields,
    }
    return Download(url=url, **given)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("waiting", "clicked"),
    [
        (job(), link()),
        (job(), link(filename="Lumen-44(1).iso")),  # Firefox's copy beside the one it has
        (job(), link(filename="Lumen-44 (12).iso")),  # Chromium's
        (job(), link(filename="LUMEN-44.ISO")),
        (job(), link(filename="8f3a.iso", url="https://cdn.example/8f3a?s=2")),  # size and site
        (job(), link(page_url=None, referrer="https://www.lumen-linux.example/")),
        (job(), link(page_url="https://mirror.example/")),  # size and name, another page
        (job(), link(size=None)),  # Firefox before it knows: name and site
        (job(size_total=None), link()),
        (job(), link(size=None, filename=None)),  # the right-click menu: the address's name
        (job(filename="my own name.iso"), link()),  # renamed here: its address still says
        (job(filename="large", url="https://h.example/a/large"), link(filename="large")),
    ],
)
def test_the_same_file_behind_a_new_address_matches(waiting: Job, clicked: Download) -> None:
    assert matches(waiting, clicked)


@pytest.mark.parametrize(
    ("waiting", "clicked"),
    [
        (job(), link(size=SIZE + 1)),  # never the same file, whatever its name
        (job(), link(size=1200, filename="SHA256SUMS", url="https://cdn.example/SHA256SUMS")),
        (job(), link(size=None, filename="Lumen-GNOME-44.iso", url="https://c.example/x")),
        (job(), link(size=None, page_url="https://other.example/")),  # a name alone says little
        # the same size by chance, from somewhere else and called something else
        (job(), link(filename="game.zip", url="https://g.example/game.zip", page_url=None)),
        # "download.php" is the script's name, not the file's
        (
            job("https://a.example/download.php?id=1", filename=None, size_total=None),
            link("https://a.example/download.php?id=2", filename=None, size=None),
        ),
        (
            job("https://a.example/get", filename=None, size_total=None),
            link("https://a.example/get", filename=None, size=None),
        ),
    ],
)
def test_another_file_never_matches(waiting: Job, clicked: Download) -> None:
    assert not matches(waiting, clicked)


def test_the_page_to_go_back_to() -> None:
    assert page_for(link()) == PAGE
    assert page_for(link(page_url=None, referrer="https://a.example/")) == "https://a.example/"
    assert page_for(link(page_url="about:blank", referrer=None)) is None
    assert page_of(job()) == PAGE and has_page(job())
    pasted = job(request=RequestInfo())
    assert page_of(pasted) == OLD and not has_page(pasted)  # nothing better is known
    by_referrer = job(request=RequestInfo(referrer="https://a.example/get"))
    assert page_of(by_referrer) == "https://a.example/get"


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "file:///etc/passwd", "moz-extension://x/y", "https://", "", None],
)
def test_only_web_pages_are_ever_opened(url: str | None) -> None:
    assert not is_web_page(url)
