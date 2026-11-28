# SPDX-License-Identifier: GPL-3.0-or-later
"""settings.toml on disk (D19): load forgivingly, save atomically, and keep the user's edits.

We use tomlkit rather than tomllib + tomli-w because it round-trips the document: comments,
key order, blank lines and unknown keys all survive a save. Someone who hand-tunes their
settings and leaves notes in the file gets their file back the way they wrote it, with only
the changed values updated.

Failure handling, in plain terms:

* **No file** → defaults. (The app writes a commented file on first run so people can find it.)
* **Unreadable or broken TOML** → the file is moved aside to `settings.toml.broken-<time>` (never
  overwritten, since it may hold hours of tweaking), and Moltrex starts with defaults.
* **Bad values** → that value uses its default, and the problem is reported and logged.
* **File from a newer Moltrex** (higher `schema_version`) → known options load, unknown ones are
  kept on disk untouched, and the version number is never lowered on save.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import cast

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Table

from moltrex.core.settings import (
    CURRENT_SCHEMA_VERSION,
    SECTIONS,
    Settings,
    from_document,
    rule_for,
    to_document,
)
from moltrex.store.atomic import atomic_write_text

SETTINGS_FILE_NAME = "settings.toml"

_HEADER = (
    "Moltrex settings. You can edit this file by hand while Moltrex is closed.\n"
    "Every option is also in Settings inside the app. Unknown keys and comments are kept.\n"
    "Delete a line to go back to its default."
)


class SettingsFile:
    """One settings.toml. Remembers the parsed document so saving preserves the user's edits."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._doc: tomlkit.TOMLDocument | None = None

    def load(self) -> tuple[Settings, list[str]]:
        """Read the file. Returns the settings plus plain-language problems (empty when clean)."""
        if not self.path.exists():
            self._doc = None
            return Settings(), []
        try:
            doc = tomlkit.parse(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, TOMLKitError) as exc:
            moved = self._quarantine()
            self._doc = None
            where = f"moved it to {moved.name}" if moved else "couldn't move it aside"
            return Settings(), [
                f"the settings file couldn't be read ({exc}); {where} and started from defaults"
            ]

        problems: list[str] = []
        version = doc.get("schema_version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            problems.append(
                f"schema_version = {version!r} isn't valid; treating the file as version 1"
            )
        elif version > CURRENT_SCHEMA_VERSION:
            problems.append(
                f"this settings file comes from a newer Moltrex (version {version}); "
                "options this version doesn't know are kept as they are"
            )
        settings, value_problems = from_document(doc.unwrap())
        self._doc = doc
        return settings, problems + value_problems

    def save(self, settings: Settings) -> None:
        """Write `settings` atomically (0600), updating only values and keeping everything else."""
        doc = self._doc if self._doc is not None else self._fresh_document()
        for section, values in to_document(settings).items():
            table = doc.get(section)
            if not isinstance(table, Table):
                table = tomlkit.table()
                doc[section] = table
            for key, value in values.items():
                if table.get(key) != value:  # only touch changed keys, so their comments stay put
                    table[key] = value

        old = doc.get("schema_version", 0)
        old_version = old if isinstance(old, int) and not isinstance(old, bool) else 0
        if old_version < CURRENT_SCHEMA_VERSION:  # never lower a newer file's version
            doc["schema_version"] = CURRENT_SCHEMA_VERSION

        atomic_write_text(self.path, tomlkit.dumps(doc), mode=0o600)
        self._doc = doc

    @staticmethod
    def _fresh_document() -> tomlkit.TOMLDocument:
        """A new file: header, version, then each section with a comment above every option."""
        doc = tomlkit.document()
        for line in _HEADER.splitlines():
            doc.add(tomlkit.comment(line))
        doc.add(tomlkit.nl())
        doc["schema_version"] = CURRENT_SCHEMA_VERSION
        defaults = to_document(Settings())
        for section in SECTIONS:
            table = tomlkit.table()
            for key, value in defaults[section].items():
                table.add(tomlkit.comment(rule_for(section, key).help))
                table.add(key, value)
            doc.add(section, table)
        return doc

    def _quarantine(self) -> Path | None:
        """Move a broken file aside so it's never overwritten. Returns where it went."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = self.path.with_name(f"{self.path.name}.broken-{stamp}")
        n = 1
        while target.exists():
            n += 1
            target = self.path.with_name(f"{self.path.name}.broken-{stamp}-{n}")
        try:
            self.path.replace(target)
        except OSError:
            return None
        return cast(Path, target)
