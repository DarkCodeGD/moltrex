# SPDX-License-Identifier: GPL-3.0-or-later
"""Sentences the core says to people, kept untranslated until the UI shows them (D54).

The core never imports Qt, but its words (the error table, refusals, settings checks) still
have to reach translators. So each sentence is written once, in English, inside
`QT_TRANSLATE_NOOP("Core", "...")`: a do-nothing marker that `pyside6-lupdate` finds by its
name, and carried as a `Words` value, which holds the English source text, an optional count and
the values that fill its `{named}` gaps. The UI translates a `Words` when it shows it
(`moltrex.ui.words.say`); everything else (logs, bug reports, the IPC protocol) uses `str()`,
which is the English.

Two rules keep this working, and tests hold both:

* The marker gets exactly two positional string literals: lupdate silently skips a call with
  keyword arguments, and can't read an f-string's gaps. Values go in `Words`'s `fields`.
* A count is `%n` (Qt's plural form), never `{count}`, so every language can pick its own plural.
  lupdate makes a plural message only from a four-argument `translate()`, so a sentence with a
  count is written `Plural.translate("Core", "... %n ...", None, n)`. English has two forms, and
  Moltrex ships no English translation, so a sentence that reads differently for one thing is a
  separate sentence with no number in it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

#: The one translation context for everything the core says.
CONTEXT = "Core"


def QT_TRANSLATE_NOOP(context: str, text: str) -> str:  # the name lupdate looks for
    """Mark `text` for translation without translating it. Returns it unchanged."""
    del context
    return text


class Plural:
    """The marker for a sentence with a count: `Plural.translate("Core", "%n files", None, n)`.
    lupdate reads a four-argument `translate()` as a plural message, so translators get a form
    for each plural their language has. It translates nothing: it returns the `Words`."""

    @staticmethod
    def translate(context: str, text: str, disambiguation: None, n: int) -> Words:
        del context, disambiguation
        return Words(text, n)


def _frozen(values: Mapping[str, object]) -> Mapping[str, str]:
    return MappingProxyType({key: str(value) for key, value in values.items()})


@dataclass(frozen=True, slots=True)
class Words:
    """One sentence for people: the English `text` (also the key a translation is found by),
    the count that picks its plural form, and the values for its `{named}` gaps."""

    text: str
    n: int | None = None
    fields: Mapping[str, str] = field(default_factory=lambda: _frozen({}))

    @classmethod
    def of(cls, text: str, n: int | None = None, **fields: object) -> Words:
        """`Words.of(QT_TRANSLATE_NOOP("Core", "must be between {lo} and {hi}"), lo=1, hi=32)`"""
        return cls(text, n, _frozen(fields))

    def fill(self, template: str) -> str:
        """`template` (this text, or its translation) with the count and the values put in."""
        if self.n is not None:
            template = template.replace("%n", str(self.n))
        return template.format_map(self.fields) if self.fields else template

    def __str__(self) -> str:
        return self.fill(self.text)
