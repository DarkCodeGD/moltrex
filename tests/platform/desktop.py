# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading desktop entries back as a desktop would, for the tests (written from the Desktop
Entry spec, separately from the code under test)."""

from __future__ import annotations

from pathlib import Path


def keys(path: Path) -> dict[str, str]:
    """The [Desktop Entry] group's keys."""
    found: dict[str, str] = {}
    group = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            group = line.strip("[]")
        elif group == "Desktop Entry" and "=" in line:
            key, value = line.split("=", 1)
            found[key] = value
    return found


def exec_args(path: Path) -> list[str]:
    """Read Exec back the way a desktop does (the Desktop Entry spec, written separately from
    the code under test): undo the file's string escapes, then split on unquoted spaces,
    undoing the quoting, then turn %% back into %."""
    line = next(x for x in path.read_text(encoding="utf-8").splitlines() if x.startswith("Exec="))
    value, i, raw = "", 0, line[len("Exec=") :]
    while i < len(raw):  # string escapes first: \\ -> \, \s -> space
        if raw[i] == "\\" and i + 1 < len(raw):
            value += {"\\": "\\", "s": " ", "t": "\t"}[raw[i + 1]]
            i += 2
        else:
            value += raw[i]
            i += 1
    args: list[str] = []
    current: str | None = None
    quoted, i = False, 0
    while i < len(value):
        c = value[i]
        if quoted and c == "\\":
            current = (current or "") + value[i + 1]
            i += 2
            continue
        if c == '"':
            quoted = not quoted
            current = current or ""
        elif c == " " and not quoted:
            if current is not None:
                args.append(current)
            current = None
        else:
            current = (current or "") + c
        i += 1
    if current is not None:
        args.append(current)
    return [a.replace("%%", "%") for a in args]
