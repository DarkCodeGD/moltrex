# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading WWW-Authenticate challenges, as real servers write them (D33)."""

from __future__ import annotations

import pytest

from moltrex.backends.http.auth import realm_of, schemes


@pytest.mark.parametrize(
    ("headers", "offered"),
    [
        (['Basic realm="files"'], {"basic"}),
        (['Digest realm="x", qop="auth", nonce="abc", algorithm=MD5'], {"digest"}),
        (['Digest realm="x", nonce="n"', 'Basic realm="x"'], {"digest", "basic"}),  # two headers
        (['Digest realm="x", nonce="n", Basic realm="x"'], {"digest", "basic"}),  # one header
        (['Basic realm="a, Digest b=1"'], {"basic"}),  # a quoted comma isn't a new challenge
        (
            ['Newauth realm="apps", type=1, title="Login", Basic realm="simple"'],
            {"newauth", "basic"},
        ),
        (['Basic realm=simple, charset="UTF-8"'], {"basic"}),
        (["Negotiate"], {"negotiate"}),
        (["NTLM TlRMTVNTUAACAAAA=="], {"ntlm"}),  # a token68 isn't a scheme
        (["Bearer"], {"bearer"}),
        ([], set()),
    ],
)
def test_schemes(headers: list[str], offered: set[str]) -> None:
    assert schemes(headers) == offered


@pytest.mark.parametrize(
    ("headers", "realm"),
    [
        (['Basic realm="Members area"'], "Members area"),
        (['Basic REALM="caps"'], "caps"),
        (["Basic realm=token"], "token"),
        (['Basic realm="say \\"hi\\""'], 'say "hi"'),
        (['Digest nonce="n", realm="second"'], "second"),
        (["Negotiate"], None),
        ([], None),
    ],
)
def test_realms(headers: list[str], realm: str | None) -> None:
    assert realm_of(headers) == realm
