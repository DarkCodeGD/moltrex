# SPDX-License-Identifier: GPL-3.0-or-later
"""Translating what people read (D54).

* QML wraps its words in `qsTr()`.
* The UI's Python calls `translate(context, text)` (Qt's, so `pyside6-lupdate` finds it), with
  only positional arguments: lupdate skips a call that has keyword arguments. A count goes in as
  the fourth argument and shows as `%n`; other values go in afterwards with `.format()`.
* The core's words (`Words`, or a plain sentence from its error table) are shown with `say()`.

`scripts/translations.py` collects all three into `translations/moltrex.ts`. Without a
translation for the user's language, every call returns the English, with `%n` filled in.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from moltrex.core.words import CONTEXT, Words

translate = QCoreApplication.translate


def say(words: Words | str) -> str:
    """The core's `words` in the user's language. A `str` is a sentence from the core's
    tables (the error table, D12), which are all marked with the "Core" context."""
    if isinstance(words, str):
        return translate(CONTEXT, words)
    return words.fill(translate(CONTEXT, words.text, None, -1 if words.n is None else words.n))
