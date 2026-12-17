# SPDX-License-Identifier: GPL-3.0-or-later
"""How a caught download is judged, and what may cross into the core with it (D57, D58).

The rule cases live in `docs/protocol-rules-cases.json`, which the extension's tests run too: the
app and the extension must never disagree about a download."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from moltrex.browser.catching import (
    address,
    cookies_for,
    file_type,
    judge,
    remembered,
    request_for,
)
from moltrex.browser.question import Answer, AskRelay, Question
from moltrex.browser.rules import to_settings, to_wire
from moltrex.core.settings import BrowserSettings, Settings, with_changes
from moltrex.ipc import protocol

CASES_FILE = Path(__file__).parents[2] / "docs" / "protocol-rules-cases.json"
CASES: dict[str, Any] = json.loads(CASES_FILE.read_text(encoding="utf-8"))


def rules_from_wire(changes: dict[str, Any]) -> BrowserSettings:
    """Wire rules as the app stores them: through the same `set_rules` path."""
    if not changes:
        return BrowserSettings()
    parsed = protocol.parse({"v": 1, "type": "set_rules", "id": 1, "changes": changes})
    assert isinstance(parsed, protocol.SetRules)
    return with_changes(Settings(), {"browser": to_settings(parsed.changes)}).browser


def download(**fields: Any) -> protocol.Download:
    parsed = protocol.parse({"v": 1, "type": "catch", "id": 1, "download": fields})
    assert isinstance(parsed, protocol.Catch)
    return parsed.download


def test_the_shared_cases_start_from_the_app_s_own_defaults() -> None:
    assert CASES["defaults"] == to_wire(BrowserSettings(), 1)


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["name"] for c in CASES["cases"]])
def test_every_shared_rule_case(case: dict[str, Any]) -> None:
    verdict = judge(rules_from_wire(case.get("rules", {})), download(**case["download"]))
    assert verdict.action == case["expect"]
    if "site" in case:
        assert verdict.site == case["site"]


@pytest.mark.parametrize(
    ("filename", "url", "kind"),
    [
        ("Thesis.PDF", "https://x.example/get", "pdf"),
        (None, "https://x.example/a%20b.tar.GZ?x=1", "gz"),
        (None, "https://x.example/", ""),
        (".bashrc", "https://x.example/x", ""),
        ("archive.", "https://x.example/x", ""),
        (None, "http://[", ""),
    ],
)
def test_the_file_type_is_the_name_s_last_extension(
    filename: str | None, url: str, kind: str
) -> None:
    assert file_type(filename, url) == kind


def test_a_broken_address_belongs_to_no_site() -> None:
    verdict = judge(BrowserSettings(), download(url="http://[", referrer="https://["))
    assert (verdict.action, verdict.site) == ("ask", "")


def test_moltrex_downloads_where_the_download_ended_up() -> None:
    """Chromium's `url` starts the redirect chain, and counts a page's meta refresh: in real
    Chrome it was the HTML page that led to the file (scripts/e2e_catch.py, D65)."""
    via_page = download(url="https://x.example/wait", final_url="https://cdn.example/f.iso")
    assert address(via_page) == "https://cdn.example/f.iso"
    assert address(download(url="https://x.example/f.iso")) == "https://x.example/f.iso"


def test_remembering_a_site_moves_it_between_the_lists() -> None:
    rules = BrowserSettings(always_sites="a.example b.example", never_sites="c.example")
    assert remembered(rules, "c.example", moltrex=True) == {
        "always_sites": "a.example b.example c.example",
        "never_sites": "",
    }
    assert remembered(rules, "a.example", moltrex=False) == {
        "always_sites": "b.example",
        "never_sites": "c.example a.example",
    }


# --- what crosses into the core (golden rule 4) ------------------------------------------------


def cookie(name: str, domain: str, *, host_only: bool = True) -> dict[str, object]:
    return {
        "name": name, "value": f"{name}-secret", "domain": domain, "path": "/", "secure": True,
        "http_only": True, "host_only": host_only, "expires": 1.8e9,
    }  # fmt: skip


def test_only_cookies_for_the_download_s_own_hosts_cross() -> None:
    caught = download(
        url="https://lumen-linux.example/get/f.iso",
        final_url="https://mirror.lumen-linux.example/f.iso",
        cookies=[
            cookie("host", "lumen-linux.example"),  # the address itself
            cookie("parent", ".lumen-linux.example", host_only=False),  # covers the mirror
            cookie("mirror", "mirror.lumen-linux.example"),  # where it ended up
            cookie("sub_only", "dl.lumen-linux.example"),  # neither host
            cookie("look_alike", "notlumen-linux.example", host_only=False),
            cookie("host_only_parent", "example", host_only=True),  # not a domain cookie
            cookie("elsewhere", "ads.example"),
        ],
    )
    kept = cookies_for(caught)
    assert [c.name for c in kept] == ["host", "parent", "mirror"]
    assert kept[0].secure and kept[0].expires == 1.8e9 and kept[0].value == "host-secret"


def test_a_domain_cookie_never_reaches_an_ip_address() -> None:
    caught = download(url="http://10.0.0.5/f.iso", cookies=[cookie("x", ".0.0.5", host_only=False)])
    assert cookies_for(caught) == ()


def test_the_request_looks_like_the_browser_s_and_carries_no_cookie_header() -> None:
    caught = download(
        url="https://x.example/f.iso",
        referrer="https://x.example/get",
        headers={"user-agent": "Firefox/161.0", "accept-language": "en-GB", "cookie": "a=b"},
    )
    request = request_for(caught)
    assert request.referrer == "https://x.example/get"
    assert request.user_agent == "Firefox/161.0"
    assert request.headers == (("Accept-Language", "en-GB"),)
    assert request_for(download(url="https://x.example/f.iso")).headers == ()


# --- the relay to the question window -------------------------------------------------------------

QUESTION = Question("1:2", "https://x.example/f.iso", "f.iso", None, "x.example", "firefox")


class Window:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.withdrawn: list[str] = []

    def ask(self, question: Question, answered: object) -> None:
        del answered
        self.asked.append(question.key)

    def withdraw(self, key: str) -> None:
        self.withdrawn.append(key)


def test_with_no_window_lent_the_browser_keeps_its_download_at_once() -> None:
    answers: list[Answer] = []
    relay = AskRelay()
    relay.ask(QUESTION, answers.append)
    relay.withdraw("1:2")  # nothing to withdraw from: fine
    assert answers == [Answer(moltrex=False)]


def test_a_lent_window_is_asked_until_it_goes() -> None:
    answers: list[Answer] = []
    relay, window = AskRelay(), Window()
    relay.set(window)
    relay.ask(QUESTION, answers.append)
    relay.withdraw("1:2")
    assert (window.asked, window.withdrawn, answers) == (["1:2"], ["1:2"], [])
    relay.set(None)
    relay.ask(QUESTION, answers.append)
    assert window.asked == ["1:2"] and answers == [Answer(moltrex=False)]


def test_a_question_before_the_window_is_up_waits_for_it() -> None:
    answers: list[Answer] = []
    relay, window = AskRelay(starting=True), Window()
    relay.ask(QUESTION, answers.append)
    relay.ask(replace(QUESTION, key="1:3"), answers.append)
    relay.withdraw("1:3")  # cancelled in the browser meanwhile: never asked
    assert answers == []
    relay.set(window)
    relay.set(window)
    assert (window.asked, window.withdrawn, answers) == (["1:2"], [], [])  # once


def test_a_window_that_never_comes_up_gives_early_questions_to_the_browser() -> None:
    answers: list[Answer] = []
    relay = AskRelay(starting=True)
    relay.ask(QUESTION, answers.append)
    relay.set(None)
    assert answers == [Answer(moltrex=False)]
