# SPDX-License-Identifier: GPL-3.0-or-later
"""The translation pipeline (D54): the template holds every string the code has, today.

tests/ui/test_translated.py proves the other half: that every word on screen goes through it.
"""

from __future__ import annotations

import importlib.util
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path
from types import ModuleType

from moltrex.core.failures import EXPLAIN
from moltrex.core.settings import why_invalid

ROOT = Path(__file__).resolve().parent.parent


@cache
def scripts() -> ModuleType:
    """scripts/translations.py, loaded as a module."""
    spec = importlib.util.spec_from_file_location(
        "translations", ROOT / "scripts" / "translations.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def messages(ts: Path) -> dict[tuple[str, str], bool]:
    """(context, source) -> whether it's a plural (%n) message."""
    found: dict[tuple[str, str], bool] = {}
    for context in ET.parse(ts).getroot().iter("context"):  # noqa: S314 - our own file
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            found[(name, message.findtext("source") or "")] = message.get("numerus") == "yes"
    return found


def test_the_template_is_up_to_date() -> None:
    assert scripts().is_current(), (
        "translations/moltrex.ts doesn't match the code's strings: "
        "run `uv run python scripts/translations.py` and commit the result"
    )


def test_the_core_words_reach_the_template() -> None:
    """The core's markers are pure Python: lupdate must still find every one."""
    found = messages(scripts().TEMPLATE)
    for explanation in EXPLAIN.values():
        assert ("Core", explanation.message) in found
        assert ("Core", explanation.action) in found
    why = why_invalid("connections", "per_download", 0)
    assert why is not None and ("Core", why.text) in found
    assert found[
        ("Core", "Moltrex couldn't move %n files to the Trash, so they're still in the list.")
    ]


def test_every_part_of_the_ui_is_in_the_template() -> None:
    contexts = {context for context, _ in messages(scripts().TEMPLATE)}
    assert {"Core", "Controller", "Format", "JobList", "Logins", "KeepAwake"} <= contexts
    assert {"Main", "AddDialog", "SettingsPage", "SignInDialog", "WelcomeCard"} <= contexts


def test_counts_are_plurals_and_nothing_else_is() -> None:
    for (context, source), plural in messages(scripts().TEMPLATE).items():
        assert plural == ("%n" in source), (context, source)


def test_the_template_has_no_translations_or_line_numbers() -> None:
    text = scripts().TEMPLATE.read_text(encoding="utf-8")
    assert "<location" not in text  # line numbers would make every code change touch it
    root = ET.parse(scripts().TEMPLATE).getroot()  # noqa: S314 - our own file
    assert all(not (t.text or "").strip() for t in root.iter("translation"))
