# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser rules in both forms (D58): settings.toml's `[browser]` section and the protocol's
rules object, and that a change made in either shows up the same in the other."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from moltrex.browser.rules import RulesRefused, changed, to_settings, to_wire
from moltrex.core.settings import (
    MAX_SITES,
    BrowserSettings,
    InvalidSettingError,
    Settings,
    from_document,
    with_changes,
)
from moltrex.ipc import protocol


def set_rules(changes: dict[str, object]) -> dict[str, object]:
    """A `set_rules` change as the app gets it: through the protocol's parser first."""
    request = protocol.parse({"v": 1, "type": "set_rules", "id": 5, "changes": changes})
    assert isinstance(request, protocol.SetRules)
    return to_settings(request.changes)


def applied(changes: dict[str, object], start: Settings | None = None) -> dict[str, object]:
    settings = with_changes(start or Settings(), {"browser": set_rules(changes)})
    return to_wire(settings.browser, rev=2)


def test_the_defaults_on_the_wire() -> None:
    assert to_wire(BrowserSettings(), rev=1) == {
        "rev": 1,
        "when": "ask",
        "min_size": 1048576,
        "skip_types": ["pdf", "ics", "json"],
        "sites": [],
        "bypass_key": "alt",
        "context_menu": True,
        "private_windows": False,
    }


def test_every_rule_round_trips_through_the_settings() -> None:
    changes: dict[str, object] = {
        "when": "take",
        "min_size": 5 * 1048576,
        "skip_types": ["torrent", "pdf"],
        "sites": [
            {"site": "lumen-linux.example", "mode": "always"},
            {"site": "bank.example", "mode": "never"},
        ],
        "bypass_key": "ctrl+alt",
        "context_menu": False,
        "private_windows": True,
    }
    wire = applied(changes)
    assert wire == {
        "rev": 2,
        **changes,
        "sites": [  # the never list first: it wins
            {"site": "bank.example", "mode": "never"},
            {"site": "lumen-linux.example", "mode": "always"},
        ],
    }


def test_a_change_replaces_only_the_rules_it_names() -> None:
    wire = applied({"when": "leave"})
    assert wire["when"] == "leave"
    assert wire["skip_types"] == ["pdf", "ics", "json"]


def test_sizes_are_kept_to_the_nearest_kib() -> None:
    assert applied({"min_size": 1000})["min_size"] == 1024
    assert applied({"min_size": 500})["min_size"] == 0
    assert applied({"min_size": 0})["min_size"] == 0


def test_a_repeated_site_takes_its_last_mode_and_names_are_lower_case() -> None:
    wire = applied({"sites": [
        {"site": "Lumen-Linux.example", "mode": "never"},
        {"site": "lumen-linux.example", "mode": "always"},
    ]})  # fmt: skip
    assert wire["sites"] == [{"site": "lumen-linux.example", "mode": "always"}]


def test_types_lose_repeats() -> None:
    assert applied({"skip_types": ["zip", "zip", "iso"]})["skip_types"] == ["zip", "iso"]


@pytest.mark.parametrize(
    ("changes", "field", "words"),
    [
        ({"sites": [{"site": "not a site", "mode": "always"}]}, "sites", "isn't a website's name"),
        ({"sites": [{"site": "-bad.example", "mode": "never"}]}, "sites", "-bad.example"),
        ({"sites": [{"site": "a" * 64 + ".example", "mode": "never"}]}, "sites", "isn't"),
        ({"min_size": 200 * 1024**4}, "min_size", "Must be between 0 and 100000000."),
    ],
)
def test_a_value_the_settings_refuse_names_its_rule(
    changes: dict[str, object], field: str, words: str
) -> None:
    with pytest.raises(RulesRefused) as refused:
        set_rules(changes)
    assert refused.value.field == field
    assert words in str(refused.value)


def test_sites_from_a_hand_edited_file_are_tidied_and_never_wins() -> None:
    settings, problems = from_document(
        {
            "browser": {
                "always_sites": "Lumen-Linux.example  bank.example",
                "never_sites": "bank.example",
            }
        }
    )
    assert problems == []
    assert to_wire(settings.browser, rev=1)["sites"] == [
        {"site": "bank.example", "mode": "never"},
        {"site": "lumen-linux.example", "mode": "always"},
    ]


def test_file_types_from_a_hand_edited_file_may_have_their_dot_and_capitals() -> None:
    settings, problems = from_document({"browser": {"skip_types": ".PDF iso .pdf"}})
    assert problems == []
    assert to_wire(settings.browser, rev=1)["skip_types"] == ["pdf", "iso"]


def test_a_broken_list_in_the_file_falls_back_to_its_default_with_a_reason() -> None:
    settings, problems = from_document({"browser": {"never_sites": "bank.example not/a/site"}})
    assert settings.browser.never_sites == ""
    assert len(problems) == 1 and "not/a/site isn't a website's name" in problems[0]


def test_changing_a_list_strictly_refuses_what_loading_forgives() -> None:
    with pytest.raises(InvalidSettingError, match="isn't a file type"):
        with_changes(Settings(), {"browser": {"skip_types": "pdf tar.gz"}})


def test_two_full_lists_are_cut_to_what_the_protocol_carries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    always = " ".join(f"a{i}.example" for i in range(MAX_SITES))
    never = " ".join(f"n{i}.example" for i in range(10))
    browser = replace(BrowserSettings(), always_sites=always, never_sites=never)
    with caplog.at_level(logging.WARNING):
        sites = to_wire(browser, rev=1)["sites"]
    assert isinstance(sites, list) and len(sites) == MAX_SITES
    assert sites[0] == {"site": "n0.example", "mode": "never"}  # the never ones are kept first
    assert "More than 2000 site rules" in caplog.text


def test_changed_sees_every_rule() -> None:
    base = BrowserSettings()
    assert not changed(base, BrowserSettings())
    for name, value in [("when", "take"), ("never_sites", "x.example"), ("private_windows", True)]:
        assert changed(base, replace(base, **{name: value}))
