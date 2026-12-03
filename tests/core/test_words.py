# SPDX-License-Identifier: GPL-3.0-or-later
"""The core's words stay translatable (D54): marked the way lupdate reads them, filled in right."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import moltrex.core
from moltrex.core.errors import CoreError, TrashError, UnknownJobError
from moltrex.core.settings import why_invalid
from moltrex.core.words import CONTEXT, QT_TRANSLATE_NOOP, Words

CORE = Path(moltrex.core.__file__).parent
SOURCES = sorted(CORE.glob("*.py"))


def _name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return f"{_name(func.value)}.{func.attr}"
    return ""


def _calls(path: Path) -> list[tuple[str, ast.Call]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [(_name(n.func), n) for n in ast.walk(tree) if isinstance(n, ast.Call)]


def _is_text(node: ast.expr) -> bool:
    return isinstance(node, ast.JoinedStr) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def test_every_marker_is_one_lupdate_can_read() -> None:
    """Two positional literals and the core's one context: lupdate silently skips a marker with
    keyword arguments, and can't read an f-string."""
    found = 0
    for path in SOURCES:
        for name, call in _calls(path):
            if name not in {"QT_TRANSLATE_NOOP", "Plural.translate"}:
                continue
            found += 1
            where = f"{path.name}:{call.lineno}"
            plural = name == "Plural.translate"
            assert not call.keywords and len(call.args) == (4 if plural else 2), where
            context, text = call.args[:2]
            assert isinstance(context, ast.Constant) and context.value == CONTEXT, where
            assert isinstance(text, ast.Constant) and isinstance(text.value, str), where
            assert "{count}" not in text.value, f"{where}: a count is %n"
            assert ("%n" in text.value) == plural, f"{where}: %n needs Plural.translate"
    assert found > 60  # the error table alone has 46


def _core_errors(cls: type[CoreError] = CoreError) -> set[str]:
    return {cls.__name__}.union(*(_core_errors(sub) for sub in cls.__subclasses__()))


def test_no_sentence_reaches_people_unmarked() -> None:
    """A `CoreError` or `Words` built straight from a string literal would skip the translators.
    (Errors that only programmers see, like ValueError, stay plain English.)"""
    takes = _core_errors() | {"Words", "Words.of", "Explanation"}
    assert {"InvalidActionError", "TrashError"} <= takes
    for path in SOURCES:
        for name, call in _calls(path):
            takes_words = name in takes
            if takes_words and call.args and _is_text(call.args[0]):
                pytest.fail(f"{path.name}:{call.lineno}: wrap the sentence in QT_TRANSLATE_NOOP")
            if name == "Explanation":
                for arg in call.args[:2]:
                    assert isinstance(arg, ast.Call) and _name(arg.func) == "QT_TRANSLATE_NOOP"


def test_the_marker_gives_the_text_back() -> None:
    assert QT_TRANSLATE_NOOP("Core", "Can't find the server.") == "Can't find the server."


def test_words_fill_in_the_count_and_the_values() -> None:
    assert str(Words.of("Must be between {lo} and {hi}.", lo=1, hi=32)) == (
        "Must be between 1 and 32."
    )
    assert str(Words("%n files couldn't move.", 3)) == "3 files couldn't move."
    translated = Words.of("Entre {lo} et {hi}.", lo=1, hi=32).fill("Zwischen {lo} und {hi}.")
    assert translated == "Zwischen 1 und 32."


def test_words_are_frozen_values() -> None:
    words = Words.of("x {a}", a=1)
    assert words == Words.of("x {a}", a="1")
    with pytest.raises(TypeError):
        words.fields["a"] = "2"  # type: ignore[index]


def test_errors_carry_their_words() -> None:
    assert UnknownJobError("j").words == Words("That download isn't in the list any more.")
    assert str(UnknownJobError("j")) == "That download isn't in the list any more."
    one, many = TrashError(1), TrashError(4)
    assert one.words.n is None and "this file" in str(one)
    assert many.words.n == 4 and str(many).startswith("Moltrex couldn't move 4 files")
    assert isinstance(CoreError("A plain sentence.").words, Words)


def test_settings_reasons_are_whole_sentences() -> None:
    why = why_invalid("connections", "per_download", 99)
    assert why == Words.of("Must be between {lo} and {hi}.", lo=1, hi=32)
    assert str(why) == "Must be between 1 and 32."
    assert why_invalid("connections", "per_download", 8) is None
