# SPDX-License-Identifier: GPL-3.0-or-later
"""Which site "Do the same for <site>" means (D57, D58): the page people clicked on."""

from __future__ import annotations

import pytest

from moltrex.browser.question import site_of

GH_FILE = "https://objects.githubusercontent.example/x.tar.gz"
MIRROR = "https://mirror.lumen-linux.example/f.iso"


@pytest.mark.parametrize(
    ("url", "page", "referrer", "site"),
    [
        (GH_FILE, "https://github.example/r", "", "github.example"),  # the page, not the CDN
        (MIRROR, "", "https://www.lumen-linux.example/get", "lumen-linux.example"),
        ("https://www.files.example/f.zip", "", "", "files.example"),  # the file's own host
        ("", "", "", ""),
    ],
)
def test_the_site_is_the_page_people_clicked_on(
    url: str, page: str, referrer: str, site: str
) -> None:
    assert site_of(url, page, referrer) == site
