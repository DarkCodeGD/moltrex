# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser's messages (docs/PROTOCOL.md): version negotiation, ids, what a download may
bring along, and secrets that never show up where they shouldn't (golden rules 4 and 5)."""

from __future__ import annotations

from typing import Any

import pytest

from moltrex.ipc import protocol
from moltrex.ipc.framing import ProtocolError


def hello(**fields: object) -> dict[str, object]:
    return {
        "v": 1,
        "type": "hello",
        "id": 1,
        "accepts": [1],
        "client": "moltrex-extension",
        **fields,
    }


def catch(**download: object) -> dict[str, object]:
    return {
        "v": 1,
        "type": "catch",
        "id": 2,
        "download": {"url": "https://a.test/f.iso", **download},
    }


def refused(message: dict[str, object]) -> ProtocolError:
    with pytest.raises(ProtocolError) as caught:
        protocol.parse(message)
    return caught.value


# --- hello and versions ----------------------------------------------------------------------


def test_hello_picks_the_highest_version_both_sides_speak() -> None:
    parsed = protocol.parse(hello(accepts=[1, 2], client_version="0.3.0", start=True))
    assert parsed == protocol.Hello(
        id=1, version=1, client="moltrex-extension", client_version="0.3.0", start=True
    )


def test_a_newer_extensions_hello_is_read_and_turned_away_politely() -> None:
    exc = refused(hello(v=2, accepts=[2, 3]))
    assert exc.code == "version" and exc.re == 1
    assert "Update Moltrex" in str(exc)
    reply = protocol.error_for(exc)
    assert reply["accepts"] == [1] and reply["re"] == 1


def test_an_older_extension_is_told_to_update_itself() -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(protocol, "ACCEPTED", (2,))
        assert "Update the extension" in str(refused(hello()))


def test_only_hello_may_arrive_in_another_version() -> None:
    exc = refused({"v": 2, "type": "get_status", "id": 4})
    assert exc.code == "version" and exc.re == 4


def test_an_unknown_browser_is_just_other_and_features_are_a_set() -> None:
    parsed = protocol.parse(hello(browser="netscape", features=["open_page", "open_page"]))
    assert isinstance(parsed, protocol.Hello)
    assert parsed.browser == "other" and parsed.features == {"open_page"}


# --- ids and errors ------------------------------------------------------------------------------


def test_an_error_reply_names_the_request_it_answers() -> None:
    exc = refused({"v": 1, "type": "catch", "id": 9})
    assert exc.re == 9
    assert protocol.error_for(exc) == {
        "v": 1, "type": "error", "re": 9, "code": "bad_request", "message": str(exc),
    }  # fmt: skip


def test_an_unknown_type_is_unsupported_not_bad() -> None:
    exc = refused({"v": 1, "type": "format_disk", "id": 3})
    assert exc.code == "unsupported" and exc.re == 3


def test_a_refused_rule_names_its_field() -> None:
    exc = refused({"v": 1, "type": "set_rules", "id": 5, "changes": {"min_size": -1}})
    reply = protocol.error_for(exc)
    assert (reply["code"], reply["field"], reply["re"]) == ("invalid", "min_size", 5)


def test_second_launch_requests_may_still_leave_the_id_out() -> None:
    assert protocol.parse({"v": 1, "type": "ping"}) == protocol.Ping()
    assert protocol.parse({"v": 1, "type": "ping", "id": 8}) == protocol.Ping(8)


def test_an_error_from_the_extension_answers_the_apps_request() -> None:
    message = {"v": 1, "type": "error", "re": 1, "code": "weird_new_code", "message": "No tab."}
    assert protocol.parse(message) == protocol.Failed(1, "weird_new_code", "No tab.")


def test_the_envelope_is_checked_without_reading_further() -> None:
    assert protocol.envelope({"v": 3, "type": "anything", "id": 5, "x": [1]}) == protocol.Envelope(
        3, "anything", 5, None
    )
    for bad in ({"type": "x"}, {"v": 1}, {"v": 1, "type": ""}, {"v": 1, "type": "x", "re": -1}):
        with pytest.raises(ProtocolError):
            protocol.envelope(bad)


# --- downloads, cookies, headers ------------------------------------------------------------------


def test_a_download_brings_only_the_headers_v1_takes() -> None:
    parsed = protocol.parse(
        catch(
            headers={
                "User-Agent": "Mozilla/5.0",
                "accept-language": "en-GB",
                "authorization": "Basic c2VjcmV0",
                "x-future-header": "fine",
            }
        )
    )
    assert isinstance(parsed, protocol.Catch)
    assert parsed.download.headers == (("accept-language", "en-GB"), ("user-agent", "Mozilla/5.0"))


def test_a_minimal_download_takes_the_documented_defaults() -> None:
    parsed = protocol.parse(catch())
    assert parsed == protocol.Catch(2, protocol.Download("https://a.test/f.iso"))


COOKIE: dict[str, Any] = {
    "name": "session", "value": "TOP-SECRET-COOKIE", "domain": "a.test", "path": "/",
    "secure": True, "http_only": True, "host_only": False, "expires": 1798761600,
}  # fmt: skip


def test_a_cookie_value_never_shows_in_a_repr() -> None:
    parsed = protocol.parse(catch(cookies=[COOKIE]))
    assert isinstance(parsed, protocol.Catch)
    assert parsed.download.cookies[0].value == "TOP-SECRET-COOKIE"
    for shown in (repr(parsed), repr(parsed.download), repr(parsed.download.cookies[0])):
        assert "TOP-SECRET-COOKIE" not in shown


def test_cookie_fields_are_read_as_documented() -> None:
    parsed = protocol.parse(catch(cookies=[{**COOKIE, "expires": None}]))
    assert isinstance(parsed, protocol.Catch)
    assert parsed.download.cookies == (
        protocol.Cookie("session", "TOP-SECRET-COOKIE", "a.test", "/", True, True, False, None),
    )


def test_a_refused_cookie_never_puts_its_value_in_the_reason() -> None:
    exc = refused(catch(cookies=[{**COOKIE, "secure": "TOP-SECRET-COOKIE"}]))
    assert "TOP-SECRET-COOKIE" not in str(exc)


def test_half_a_character_is_refused_in_any_text() -> None:
    """A lone surrogate: no file, database or reply could hold it."""
    half = "a\ud83d"
    for message in (
        catch(filename=half),
        catch(url=f"https://a.test/{half}"),
        catch(cookies=[{**COOKIE, "value": half}]),
        {"v": 1, "type": "open", "urls": [half]},
    ):
        assert "isn't valid text" in str(refused(message))


def test_a_cookie_that_never_expires_in_practice_is_fine_but_not_an_endless_number() -> None:
    parsed = protocol.parse(catch(cookies=[{**COOKIE, "expires": 2**63}]))
    assert isinstance(parsed, protocol.Catch)
    assert parsed.download.cookies[0].expires == 2.0**63
    assert "expires" in str(refused(catch(cookies=[{**COOKIE, "expires": 10**400}])))


# --- rules ---------------------------------------------------------------------------------------


def test_rule_changes_come_out_checked_and_frozen() -> None:
    parsed = protocol.parse(
        {
            "v": 1,
            "type": "set_rules",
            "id": 5,
            "changes": {
                "sites": [{"site": "a.test", "mode": "never"}],
                "skip_types": ["pdf", "tar"],
            },
        }
    )
    assert isinstance(parsed, protocol.SetRules)
    assert parsed.changes == {"sites": (("a.test", "never"),), "skip_types": ("pdf", "tar")}


def test_withdraw_and_page_opened_are_read() -> None:
    assert protocol.parse({"v": 1, "type": "withdraw", "catch": 2}) == protocol.Withdraw(2)
    assert protocol.parse({"v": 1, "type": "page_opened", "re": 1, "ok": False}) == (
        protocol.PageOpened(1, False)
    )
