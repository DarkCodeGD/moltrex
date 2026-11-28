# SPDX-License-Identifier: GPL-3.0-or-later
"""The settings model: forgiving on load, strict on change, lossless round trip (D19)."""

from __future__ import annotations

from dataclasses import fields

import pytest

from moltrex.core.settings import (
    SECTIONS,
    InvalidSettingError,
    Rule,
    Settings,
    from_document,
    rule_for,
    to_document,
    with_changes,
)


def test_sections_table_matches_the_settings_dataclass() -> None:
    assert list(SECTIONS) == [f.name for f in fields(Settings)]


def test_every_option_has_a_rule_with_help_and_a_valid_default() -> None:
    for section, cls in SECTIONS.items():
        for f in fields(cls):
            rule = f.metadata["rule"]
            assert isinstance(rule, Rule) and rule.help, f"{section}.{f.name} needs help text"
    settings, problems = from_document(to_document(Settings()))
    assert problems == []  # the defaults pass their own validation
    assert settings == Settings()


def test_empty_document_gives_defaults_without_complaints() -> None:
    assert from_document({}) == (Settings(), [])


def test_round_trip_is_lossless() -> None:
    custom = with_changes(
        Settings(),
        {
            "downloads": {"folder": "/data/dl", "max_simultaneous": 5},
            "speed": {"limit_kib_per_s": 2048},
            "proxy": {"mode": "manual", "url": "socks5://127.0.0.1:1080"},
        },
    )
    assert from_document(to_document(custom)) == (custom, [])


@pytest.mark.parametrize(
    ("section", "key", "bad", "reason"),
    [
        ("downloads", "organise", "yes", "true or false"),
        ("downloads", "max_simultaneous", 0, "between 1 and 20"),
        ("connections", "per_download", True, "whole number"),  # bool is not a number here
        ("connections", "per_download", 8.5, "whole number"),
        ("proxy", "mode", "auto", "one of: system, none, manual"),
        ("proxy", "url", "ftp://proxy:21", "socks5://"),
        ("proxy", "url", "127.0.0.1:1080", "http://"),
        ("advanced", "user_agent", 42, "text"),
    ],
)
def test_bad_value_on_load_falls_back_to_default_with_a_plain_problem(
    section: str, key: str, bad: object, reason: str
) -> None:
    settings, problems = from_document({section: {key: bad}})
    default = getattr(getattr(Settings(), section), key)
    assert getattr(getattr(settings, section), key) == default
    assert len(problems) == 1
    assert f"{section}.{key}" in problems[0] and reason in problems[0]
    assert "using the default" in problems[0]


def test_one_bad_value_does_not_spoil_its_neighbours() -> None:
    settings, problems = from_document({"connections": {"per_download": 999, "retries": 2}})
    assert settings.connections.per_download == 8  # default
    assert settings.connections.retries == 2  # kept
    assert len(problems) == 1


def test_section_that_is_not_a_table_uses_defaults() -> None:
    settings, problems = from_document({"speed": 500})
    assert settings.speed == Settings().speed
    assert "[speed]" in problems[0]


def test_unknown_keys_are_ignored_by_the_model() -> None:
    # The file layer keeps them on disk; the model just doesn't care.
    assert from_document({"downloads": {"future_option": 1}, "plugins": {"x": 1}}) == (
        Settings(),
        [],
    )


def test_with_changes_applies_valid_changes_and_leaves_the_original_alone() -> None:
    original = Settings()
    changed = with_changes(original, {"speed": {"limit_kib_per_s": 500}})
    assert changed.speed.limit_kib_per_s == 500
    assert original.speed.limit_kib_per_s == 0
    assert changed.downloads == original.downloads


def test_with_changes_is_all_or_nothing_and_lists_every_problem() -> None:
    with pytest.raises(InvalidSettingError) as err:
        with_changes(
            Settings(),
            {
                "speed": {"limit_kib_per_s": 500},  # valid, but must not be applied alone
                "connections": {"per_download": 0},
                "downloads": {"colour": "blue"},
                "nope": {"x": 1},
            },
        )
    problems = err.value.problems
    assert len(problems) == 3
    assert any("connections.per_download" in p for p in problems)
    assert any("downloads.colour is not a setting" in p for p in problems)
    assert any("no [nope] section" in p for p in problems)


def test_rule_for_unknown_option_raises() -> None:
    assert rule_for("speed", "limit_kib_per_s").kind == "int"
    with pytest.raises(KeyError):
        rule_for("speed", "warp")
