# SPDX-License-Identifier: GPL-3.0-or-later
"""Scrub secrets out of text before it is logged or shown as error details (golden rule 4).

Moltrex carries the user's browser cookies, login headers and signed download URLs, and any
of them can turn up in a log line: a debug dump of request headers, or an aiohttp exception
whose message embeds the full URL with its `?X-Amz-Signature=...`. Instead of trusting every
call site to remember, the log formatter runs everything through `redact_text()` (see
`moltrex.logsetup`), so this module is the single choke point.

It over-redacts on purpose: a log line that says `key=<redacted>` costs nothing, and a leaked
session cookie costs the user their account.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import cast

REDACTED = "<redacted>"

#: Header names whose values are always secret (compared case-insensitively).
SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-auth-token",
        "x-csrf-token",
        "x-xsrf-token",
    }
)

#: Query/form parameter names that carry credentials in signed or temporary download links
#: (S3, Google Cloud Storage, CloudFront, generic token links).
SENSITIVE_PARAMS: frozenset[str] = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth",
        "authorization",
        "key",
        "api_key",
        "apikey",
        "password",
        "passwd",
        "pwd",
        "secret",
        "signature",
        "sig",
        "x-amz-signature",
        "x-amz-credential",
        "x-amz-security-token",
        "x-goog-signature",
        "x-goog-credential",
        "googleaccessid",
        "policy",
        "key-pair-id",
        "session",
        "sessionid",
        "sid",
    }
)


def _alternation(names: Iterable[str]) -> str:
    # Longest first, so "x-amz-signature" wins over "signature" inside the alternation.
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))


_HEADERS = _alternation(SENSITIVE_HEADERS)
_PARAMS = _alternation(SENSITIVE_PARAMS)

# Each rule is (pattern, replacement). They run in order and are idempotent: running
# redact_text() twice gives the same result as running it once.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # 1. Quoted key/value pairs, as in dict reprs and JSON: {'Cookie': 'a=b'} / {"cookie": "a=b"}
    (
        re.compile(rf"""(?i)(["'])({_HEADERS}|{_PARAMS})\1(\s*:\s*)(["'])(?:(?!\4).)*\4"""),
        rf"\1\2\1\3\4{REDACTED}\4",
    ),
    # 2. Header lines: "Cookie: a=b; c=d" / "Authorization: Bearer x" (value runs to end of line)
    (re.compile(rf"(?im)\b({_HEADERS})(\s*:\s*)[^\r\n]+"), rf"\1\2{REDACTED}"),
    # 3. URL query parameters: ?token=abc&sig=def  (also ; separators)
    (re.compile(rf"(?i)([?&;](?:{_PARAMS})=)[^&#\s'\"<>]*"), rf"\1{REDACTED}"),
    # 4. Passwords in URLs: https://user:secret@host/
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@"), rf"\1{REDACTED}@"),
    # 5. Bare key=value secrets in free text: "login failed, password=hunter2"
    (
        re.compile(
            r"(?i)(?<![\w-])(password|passwd|secret|token|access_token|refresh_token|api_key|apikey)"
            r"(\s*=\s*)(?!<redacted>)[^\s&#'\",;]+"
        ),
        rf"\1\2{REDACTED}",
    ),
    # 6. Auth schemes followed by a credential anywhere in text
    (
        re.compile(r"\b(Bearer|Basic|Digest)\s+(?!<redacted>)[A-Za-z0-9._~+/=-]{8,}"),
        rf"\1 {REDACTED}",
    ),
)


def redact_text(text: str) -> str:
    """Return `text` with every recognisable secret replaced by `<redacted>`."""
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def redact_url(url: str) -> str:
    """Return `url` with credential-bearing query parameters and URL passwords redacted."""
    return redact_text(url)


def redact_headers(headers: Mapping[str, str] | Iterable[tuple[str, str]]) -> dict[str, str]:
    """Return a copy of `headers` that is safe to log: secret header values are replaced."""
    # isinstance() can't narrow the Mapping's key/value types, so say what we already know.
    pairs: Iterable[tuple[str, str]] = (
        cast("Mapping[str, str]", headers).items() if isinstance(headers, Mapping) else headers
    )
    return {
        name: REDACTED if name.lower() in SENSITIVE_HEADERS else redact_text(value)
        for name, value in pairs
    }
