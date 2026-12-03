# SPDX-License-Identifier: GPL-3.0-or-later
"""The UI shows the core's words in the user's language (D54)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import pytest
from PySide6.QtCore import QCoreApplication, QLocale, QTranslator
from pytestqt.qtbot import QtBot

from moltrex.core.errors import TrashError
from moltrex.core.failures import EXPLAIN, ErrorKind
from moltrex.core.words import Words
from moltrex.ui.words import install, say, translate
from tests.test_translations import scripts


class German(QTranslator):
    """A tiny stand-in translation: only "Core" and only these sentences."""

    WORDS: ClassVar[dict[str, str]] = {
        "Can't find the server.": "Server nicht gefunden.",
        "Must be between {lo} and {hi}.": "Muss zwischen {lo} und {hi} liegen.",
        "Moltrex couldn't move %n files to the Trash, so they're still in the list.": (
            "%n Dateien konnten nicht in den Papierkorb."
        ),
    }

    def translate(
        self, context: str, source: str, disambiguation: str | None = None, n: int = -1
    ) -> str | None:
        del disambiguation, n
        return self.WORDS.get(source) if context == "Core" else None  # None: no translation


@pytest.fixture
def german(qtbot: QtBot) -> Iterator[None]:
    del qtbot
    translator = German()
    QCoreApplication.installTranslator(translator)
    yield
    QCoreApplication.removeTranslator(translator)


def test_untranslated_words_are_the_english(qtbot: QtBot) -> None:
    del qtbot
    assert say(EXPLAIN[ErrorKind.DNS].message) == "Can't find the server."
    assert say(TrashError(3).words) == (
        "Moltrex couldn't move 3 files to the Trash, so they're still in the list."
    )
    assert say(Words.of("Must be between {lo} and {hi}.", lo=1, hi=32)) == (
        "Must be between 1 and 32."
    )


@pytest.mark.usefixtures("german")
def test_the_core_words_are_looked_up_in_the_users_language() -> None:
    assert say(EXPLAIN[ErrorKind.DNS].message) == "Server nicht gefunden."
    assert say(Words.of("Must be between {lo} and {hi}.", lo=1, hi=32)) == (
        "Muss zwischen 1 und 32 liegen."
    )
    assert say(TrashError(3).words) == "3 Dateien konnten nicht in den Papierkorb."
    assert say("Not in the stand-in.") == "Not in the stand-in."  # falls back to English
    assert translate("Other", "Can't find the server.") == "Can't find the server."


GERMAN_TS = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="de">
<context>
    <name>Controller</name>
    <message>
        <source>All done</source>
        <translation>Alles erledigt</translation>
    </message>
</context>
</TS>
"""


def test_the_desktops_language_is_loaded_when_moltrex_speaks_it(
    qtbot: QtBot, tmp_path: Path
) -> None:
    del qtbot
    (tmp_path / "moltrex_de.ts").write_text(GERMAN_TS, encoding="utf-8")
    scripts().release(tmp_path / "moltrex_de.ts", tmp_path / "moltrex_de.qm")
    app = QCoreApplication.instance()
    assert app is not None
    assert install(app, QLocale("fr_FR"), tmp_path) == []  # no French: English it is
    installed = install(app, QLocale("de_AT"), tmp_path)  # Austrian German finds German
    try:
        assert installed
        assert translate("Controller", "All done") == "Alles erledigt"
    finally:
        for translator in installed:
            QCoreApplication.removeTranslator(translator)
    assert translate("Controller", "All done") == "All done"
