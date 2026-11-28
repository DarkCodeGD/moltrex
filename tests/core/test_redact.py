# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden rule 4: secrets never survive redaction, and harmless text is left alone."""

from __future__ import annotations

import pytest

from moltrex.core.redact import REDACTED, redact_headers, redact_text, redact_url

SECRET = "s3cr3tVALUE123"


@pytest.mark.parametrize(
    "text",
    [
        f"Cookie: session={SECRET}; theme=dark",
        f"set-cookie: id={SECRET}; Path=/",
        f"Authorization: Bearer {SECRET}",
        f"PROXY-AUTHORIZATION: Basic {SECRET}",
        f"request headers: {{'Cookie': 'sid={SECRET}', 'Accept': '*/*'}}",
        f'{{"authorization": "Bearer {SECRET}", "range": "bytes=0-"}}',
        f"GET https://bucket.s3.amazonaws.com/f.iso?X-Amz-Signature={SECRET}&X-Amz-Expires=300",
        f"https://cdn.example.com/f.zip?token={SECRET}",
        f"https://storage.googleapis.com/b/o?GoogleAccessId=x&Signature={SECRET}",
        f"https://d111.cloudfront.net/v.mp4?Policy={SECRET}&Key-Pair-Id=APK",
        f"ftp://joe:{SECRET}@files.example.org/pub/",
        f"login failed: password={SECRET}",
        f"retrying with api_key = {SECRET}",
        f"upstream said: Bearer {SECRET}",
        f"ClientResponseError: 403, url='https://x.io/dl?sig={SECRET}'",
    ],
)
def test_secret_is_removed(text: str) -> None:
    out = redact_text(text)
    assert SECRET not in out
    assert REDACTED in out


@pytest.mark.parametrize(
    "text",
    [
        "Downloaded ubuntu-24.04.iso (5.7 GB) in 4m12s",
        "GET https://example.com/files/report.pdf?page=2&lang=en",
        "Content-Length: 1048576",
        "Range: bytes=0-1023",
        "state changed: queued -> running",
    ],
)
def test_harmless_text_is_untouched(text: str) -> None:
    assert redact_text(text) == text


def test_url_keeps_non_secret_params_and_structure() -> None:
    url = f"https://dl.example.com/a/b.iso?lang=en&token={SECRET}&mirror=3#frag"
    assert (
        redact_url(url) == f"https://dl.example.com/a/b.iso?lang=en&token={REDACTED}&mirror=3#frag"
    )


def test_longest_param_name_wins() -> None:
    # "x-amz-signature" must be matched whole, not leave "x-amz-" dangling around "signature".
    assert redact_url(f"?X-Amz-Signature={SECRET}") == f"?X-Amz-Signature={REDACTED}"


def test_redaction_is_idempotent() -> None:
    text = f"Cookie: a={SECRET}\nAuthorization: Bearer {SECRET} https://u:{SECRET}@h/?sig={SECRET}"
    once = redact_text(text)
    assert redact_text(once) == once


def test_redact_headers_masks_sensitive_and_scrubs_the_rest() -> None:
    headers = {
        "Cookie": f"sid={SECRET}",
        "Authorization": f"Bearer {SECRET}",
        "Referer": f"https://site.example/page?token={SECRET}",
        "Accept": "*/*",
    }
    safe = redact_headers(headers)
    assert safe["Cookie"] == REDACTED
    assert safe["Authorization"] == REDACTED
    assert SECRET not in safe["Referer"]
    assert safe["Accept"] == "*/*"
    assert headers["Cookie"] == f"sid={SECRET}"  # the original is not modified


def test_redact_headers_accepts_pairs() -> None:
    assert redact_headers([("cookie", "x=1"), ("Accept", "*/*")]) == {
        "cookie": REDACTED,
        "Accept": "*/*",
    }
