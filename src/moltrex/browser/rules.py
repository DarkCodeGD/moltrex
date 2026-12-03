# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser rules (D58) in both of their forms, and the way between them.

In `settings.toml` they are the `[browser]` section: friendly to edit by hand (sizes in KiB,
lists as space-separated words, sites in two lists). On the wire they are the protocol's rules
object (docs/PROTOCOL.md, "The rules object"): sizes in bytes, JSON lists, one list of sites with
a mode each. This module turns one into the other, so neither side ever sees the other's form:

    BrowserSettings ── to_wire(settings, rev) ──► {"rev", "when", "min_size", ...}
    {"when": ..., ...} ── to_settings(changes, current) ──► {"when": ..., "min_size_kib": ...}

Pure: no I/O, no threads.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import fields
from typing import cast

from moltrex.core.settings import MAX_SITES, BrowserSettings, site_problem, why_invalid
from moltrex.core.words import Words

log = logging.getLogger(__name__)

KIB = 1024

#: Each wire rule and the settings it's stored in (`sites` is split into two lists).
_STORED_IN: dict[str, tuple[str, ...]] = {
    "when": ("when",),
    "min_size": ("min_size_kib",),
    "skip_types": ("skip_types",),
    "sites": ("always_sites", "never_sites"),
    "bypass_key": ("bypass_key",),
    "context_menu": ("context_menu",),
    "private_windows": ("private_windows",),
}


class RulesRefused(ValueError):
    """A `set_rules` change the settings model refuses: `field` names the wire rule."""

    def __init__(self, field: str, why: Words | str) -> None:
        super().__init__(str(why))
        self.field = field


def to_wire(settings: BrowserSettings, rev: int) -> dict[str, object]:
    """The rules object for `welcome`, `rules` replies and pushes: every field, always."""
    never = _words(settings.never_sites)
    always = [s for s in _words(settings.always_sites) if s not in set(never)]  # never wins
    sites = [{"site": s, "mode": "never"} for s in never]
    sites += [{"site": s, "mode": "always"} for s in always]
    if len(sites) > MAX_SITES:  # only a hand-edited file gets here: two full lists
        log.warning("More than %d site rules: the browser gets the first %d", MAX_SITES, MAX_SITES)
        sites = sites[:MAX_SITES]
    return {
        "rev": rev,
        "when": settings.when,
        "min_size": settings.min_size_kib * KIB,
        "skip_types": _words(settings.skip_types, file_types=True),
        "sites": sites,
        "bypass_key": settings.bypass_key,
        "context_menu": settings.context_menu,
        "private_windows": settings.private_windows,
    }


def to_settings(changes: Mapping[str, object]) -> dict[str, object]:
    """A `set_rules` change (already shape-checked by `ipc.protocol`) as `[browser]` settings.

    Raises RulesRefused naming the first rule the settings model refuses, with its reason in
    plain words, so the extension's options page can show it next to that rule.
    """
    stored: dict[str, object] = {}
    for rule, value in changes.items():
        match rule:
            case "min_size":
                stored["min_size_kib"] = (cast(int, value) + KIB // 2) // KIB  # nearest KiB
            case "skip_types":
                types = cast(tuple[str, ...], value)
                stored["skip_types"] = " ".join(_unique(t.lower() for t in types))
            case "sites":
                pairs = cast(tuple[tuple[str, str], ...], value)
                for site, _ in pairs:  # each one, before the join: "a b" would become two sites
                    why = site_problem(site)
                    if why is not None:
                        raise RulesRefused("sites", why)
                modes = {site.lower(): mode for site, mode in pairs}  # repeated: the last wins
                stored["always_sites"] = " ".join(s for s, m in modes.items() if m == "always")
                stored["never_sites"] = " ".join(s for s, m in modes.items() if m == "never")
            case _:
                stored[rule] = value
    for rule in changes:
        for key in _STORED_IN[rule]:
            why = why_invalid("browser", key, stored[key])
            if why is not None:
                raise RulesRefused(rule, why)
    return stored


def changed(old: BrowserSettings, new: BrowserSettings) -> bool:
    """Whether the extension would see a difference (any `[browser]` value)."""
    return any(getattr(old, f.name) != getattr(new, f.name) for f in fields(BrowserSettings))


def _words(value: str, *, file_types: bool = False) -> list[str]:
    """A stored list's words, lower case and without repeats (and a file type's leading dot,
    which a hand-edited file may well have)."""
    words = (w.lower() for w in value.split())
    return _unique(w.removeprefix(".") for w in words) if file_types else _unique(words)


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))
