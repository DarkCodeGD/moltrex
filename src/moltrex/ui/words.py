# SPDX-License-Identifier: GPL-3.0-or-later
"""Translating what people read (D54).

* QML wraps its words in `qsTr()`.
* The UI's Python calls `translate(context, text)` (Qt's, so `pyside6-lupdate` finds it), with
  only positional arguments: lupdate skips a call that has keyword arguments. A count goes in as
  the fourth argument and shows as `%n`; other values go in afterwards with `.format()`.
* The core's words (`Words`, or a plain sentence from its error table) are shown with `say()`.

`scripts/translations.py` collects all three into `translations/moltrex.ts`, and builds each
language into `i18n/moltrex_<code>.qm`. `install()` loads the one for the desktop's language at
start-up. Without one, every call returns the English, with `%n` filled in.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

from moltrex.core.words import CONTEXT, Words

log = logging.getLogger(__name__)

translate = QCoreApplication.translate

I18N_DIR = Path(__file__).parent / "i18n"


def install(
    app: QCoreApplication, locale: QLocale | None = None, folder: Path = I18N_DIR
) -> list[QTranslator]:
    """Load Moltrex's translation for `locale` (the desktop's language) into `app`, and Qt's own
    for the few words Qt itself shows. Qt's is loaded only with ours, so a window never mixes
    two languages. Returns what was installed: nothing when there's no translation for it."""
    locale = QLocale() if locale is None else locale
    ours = QTranslator(app)
    if not ours.load(locale, "moltrex", "_", str(folder)):
        ours.deleteLater()
        return []
    app.installTranslator(ours)
    installed = [ours]
    log.info("Speaking %s (%s)", locale.name(), ours.filePath())
    qt = QTranslator(app)
    qt_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if qt.load(locale, "qtbase", "_", qt_dir):
        app.installTranslator(qt)
        installed.append(qt)
    return installed


def say(words: Words | str) -> str:
    """The core's `words` in the user's language. A `str` is a sentence from the core's
    tables (the error table, D12), which are all marked with the "Core" context."""
    if isinstance(words, str):
        return translate(CONTEXT, words)
    return words.fill(translate(CONTEXT, words.text, None, -1 if words.n is None else words.n))
