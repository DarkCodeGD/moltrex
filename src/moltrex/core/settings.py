# SPDX-License-Identifier: GPL-3.0-or-later
"""The settings model (D19): every user option, its default, its allowed values and its help text.

This module is pure: it turns plain dicts (what a TOML file parses into) into a validated,
immutable `Settings` object and back. Reading and writing the actual file lives in
`moltrex.store.settings_file`.

Two validation modes, on purpose:

* **Loading** (`from_document`) is forgiving. A typo in a hand-edited file must never stop
  Moltrex from starting, so a bad value falls back to its default and comes back as a
  plain-language problem string that gets logged.
* **Changing** (`with_changes`, what the settings screen and CoreAPI call) is strict. A bad value
  raises `InvalidSettingError`, so the UI can tell the user instead of silently ignoring them.

Adding an option means adding one line to a section dataclass. Defaults, validation, the TOML
layout and the comments in a fresh settings file all come from that line.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields, replace
from typing import Any, Literal, cast

from moltrex.core.organise import DEFAULT_EXTENSIONS, FOLDERS, OrganiseRules
from moltrex.core.words import QT_TRANSLATE_NOOP, Words

CURRENT_SCHEMA_VERSION = 1

Value = bool | int | str


@dataclass(frozen=True, slots=True)
class Rule:
    """What one option accepts, plus the help text written above it in a fresh settings file."""

    kind: Literal["bool", "int", "str", "choice"]
    help: str
    lo: int | None = None
    hi: int | None = None
    choices: tuple[str, ...] = ()
    url_schemes: tuple[str, ...] = ()  # for str options holding a URL: allowed schemes ("" ok)
    check: Callable[[str], Words | None] | None = None  # for str options: what's inside them


def _bool(default: bool, help: str) -> Any:
    return field(default=default, metadata={"rule": Rule("bool", help)})


def _int(default: int, lo: int, hi: int, help: str) -> Any:
    return field(default=default, metadata={"rule": Rule("int", help, lo=lo, hi=hi)})


def _str(default: str, help: str, url_schemes: tuple[str, ...] = ()) -> Any:
    return field(default=default, metadata={"rule": Rule("str", help, url_schemes=url_schemes)})


def _list(default: str, check: Callable[[str], Words | None], help: str) -> Any:
    """A list as one string of space-separated words, which reads well in a hand-edited file."""
    return field(default=default, metadata={"rule": Rule("str", help, check=check)})


def _choice(default: str, choices: tuple[str, ...], help: str) -> Any:
    return field(default=default, metadata={"rule": Rule("choice", help, choices=choices)})


# --- Sections ------------------------------------------------------------------------------------
# Each dataclass is one [table] in settings.toml; each field is one key in it.


@dataclass(frozen=True, slots=True)
class DownloadSettings:
    folder: str = _str("", "Where downloads go. Empty = your system Downloads folder.")
    organise: bool = _bool(True, "Sort finished files into folders by type (Videos, Music, ...).")
    max_simultaneous: int = _int(3, 1, 20, "How many downloads run at the same time.")
    start_paused: bool = _bool(False, "Add new downloads paused instead of starting them.")


def _extensions(key: str) -> Any:
    return _str(
        DEFAULT_EXTENSIONS[key],
        f"File types sorted into the {FOLDERS[key]} folder: extensions, separated by spaces.",
    )


@dataclass(frozen=True, slots=True)
class OrganiseSettings:
    """Which file types go into which folder when `downloads.organise` is on (D30)."""

    videos: str = _extensions("videos")
    music: str = _extensions("music")
    pictures: str = _extensions("pictures")
    documents: str = _extensions("documents")
    archives: str = _extensions("archives")
    programs: str = _extensions("programs")
    disk_images: str = _extensions("disk_images")
    models: str = _extensions("models")

    def rules(self) -> OrganiseRules:
        return OrganiseRules.from_lists({key: getattr(self, key) for key in FOLDERS})


@dataclass(frozen=True, slots=True)
class ConnectionSettings:
    per_download: int = _int(8, 1, 32, "Connections used to speed up one download.")
    per_host: int = _int(16, 1, 64, "Max connections to one website across all downloads.")
    timeout_seconds: int = _int(30, 5, 600, "Give up on a silent connection after this long.")
    retries: int = _int(5, 0, 50, "Retries after a dropped connection before reporting an error.")


@dataclass(frozen=True, slots=True)
class SpeedSettings:
    limit_kib_per_s: int = _int(0, 0, 10_000_000, "Total speed limit in KiB/s. 0 = unlimited.")


@dataclass(frozen=True, slots=True)
class ProxySettings:
    mode: str = _choice(
        "system", ("system", "none", "manual"), "system = follow the desktop, or none / manual."
    )
    url: str = _str(
        "",
        "Used when mode = manual, e.g. socks5://127.0.0.1:1080 or http://proxy:3128",
        url_schemes=("http", "https", "socks5", "socks5h", "socks4"),
    )


@dataclass(frozen=True, slots=True)
class AppSettings:
    close: str = _choice(
        "ask",
        ("ask", "tray", "quit"),
        "Closing the window: ask (the first time), tray (keep downloading in the background) "
        "or quit.",
    )
    theme: str = _choice(
        "system", ("system", "dark", "light"), "Colours: system follows the desktop, or dark/light."
    )
    keep_awake: bool = _bool(True, "Keep the computer from sleeping while downloads run.")
    welcomed: bool = _bool(
        False, "The first-run welcome is done (hidden, or the first download was added)."
    )


# The browser's rules (D58): what the extension hands to Moltrex. Lists hold plain words, so the
# file stays easy to edit by hand; `moltrex.browser.rules` turns them into the protocol's rules.

MAX_SKIP_TYPES = 200
MAX_SITES = 2000
_FILE_TYPE = re.compile(r"[a-z0-9][a-z0-9+_-]{0,31}", re.IGNORECASE)
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SITE = re.compile(rf"(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*", re.IGNORECASE)


def site_problem(site: str) -> Words | None:
    """None if `site` is a host name a rule can hold (`example.org`, `xn--bcher-kva.example`)."""
    if _SITE.fullmatch(site):
        return None
    text = QT_TRANSLATE_NOOP("Core", "{site} isn't a website's name, like example.org.")
    return Words.of(text, site=site[:80])


def _file_types_problem(value: str) -> Words | None:
    types = value.split()
    if len(types) > MAX_SKIP_TYPES:
        return Words.of(QT_TRANSLATE_NOOP("Core", "At most {n} file types."), n=MAX_SKIP_TYPES)
    for item in types:
        if not _FILE_TYPE.fullmatch(item.removeprefix(".")):
            text = QT_TRANSLATE_NOOP("Core", "{type} isn't a file type, like pdf or zip.")
            return Words.of(text, type=item[:40])
    return None


def _sites_problem(value: str) -> Words | None:
    sites = value.split()
    if len(sites) > MAX_SITES:
        return Words.of(QT_TRANSLATE_NOOP("Core", "At most {n} websites."), n=MAX_SITES)
    return next((why for why in map(site_problem, sites) if why is not None), None)


@dataclass(frozen=True, slots=True)
class BrowserSettings:
    """What the browser extension hands to Moltrex (D57, D58). Changed in Settings -> Browser
    and in the extension's options; every browser with the extension follows the same rules."""

    when: str = _choice(
        "ask",
        ("ask", "take", "leave"),
        "When a download starts in the browser: ask, take (download with Moltrex without "
        "asking) or leave (to the browser; only the right-click menu sends to Moltrex).",
    )
    min_size_kib: int = _int(
        1024,
        0,
        100_000_000,
        "Downloads smaller than this (KiB) stay in the browser. 0 = any size goes to Moltrex.",
    )
    skip_types: str = _list(
        "pdf ics json",
        _file_types_problem,
        "File types left to the browser: extensions, separated by spaces.",
    )
    always_sites: str = _list(
        "",
        _sites_problem,
        "Websites whose downloads Moltrex always takes, separated by spaces (with subdomains).",
    )
    never_sites: str = _list(
        "",
        _sites_problem,
        "Websites whose downloads always stay in the browser, separated by spaces (wins).",
    )
    bypass_key: str = _choice(
        "alt",
        ("alt", "shift", "ctrl+alt", "none"),
        "Hold this key while clicking a download to let the browser have it.",
    )
    context_menu: bool = _bool(True, 'Show "Download link with Moltrex" on links.')
    private_windows: bool = _bool(False, "Catch downloads in private windows too.")


@dataclass(frozen=True, slots=True)
class AdvancedSettings:
    user_agent: str = _str("", "Override the User-Agent sent to websites. Empty = Moltrex default.")
    debug_logging: bool = _bool(False, "Write detailed logs (secrets are always scrubbed).")


@dataclass(frozen=True, slots=True)
class Settings:
    """All settings. Immutable: change them with `with_changes()`, which validates."""

    downloads: DownloadSettings = field(default_factory=DownloadSettings)
    organise: OrganiseSettings = field(default_factory=OrganiseSettings)
    connections: ConnectionSettings = field(default_factory=ConnectionSettings)
    speed: SpeedSettings = field(default_factory=SpeedSettings)
    proxy: ProxySettings = field(default_factory=ProxySettings)
    app: AppSettings = field(default_factory=AppSettings)
    browser: BrowserSettings = field(default_factory=BrowserSettings)
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)


#: Section name in the file -> the dataclass that models it, in file order.
#: Must list exactly the fields of `Settings` (a test keeps the two in sync).
SECTIONS: dict[str, type[Any]] = {
    "downloads": DownloadSettings,
    "organise": OrganiseSettings,
    "connections": ConnectionSettings,
    "speed": SpeedSettings,
    "proxy": ProxySettings,
    "app": AppSettings,
    "browser": BrowserSettings,
    "advanced": AdvancedSettings,
}


class InvalidSettingError(ValueError):
    """Raised by `with_changes()`; `problems` holds one plain-language line per bad value."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


# --- Validation ----------------------------------------------------------------------------------


def rule_for(section: str, key: str) -> Rule:
    """The Rule for `section.key`. Raises KeyError for an unknown option."""
    for f in fields(SECTIONS[section]):
        if f.name == key:
            return cast(Rule, f.metadata["rule"])
    raise KeyError(f"{section}.{key}")


def why_invalid(section: str, key: str, value: object) -> Words | None:
    """None if `value` suits `section.key`, else the reason as a plain sentence ("Must be between
    1 and 32."), for a form to show under the option. Raises KeyError for an unknown option."""
    return _why_invalid(rule_for(section, key), value)


def _why_invalid(rule: Rule, value: object) -> Words | None:
    """None if `value` is acceptable for `rule`, else the reason as a plain sentence."""
    match rule.kind:
        case "bool":
            if isinstance(value, bool):
                return None
            return Words(QT_TRANSLATE_NOOP("Core", "Must be true or false."))
        case "int":
            # bool is a subclass of int in Python; `true` is not a number of connections.
            if not isinstance(value, int) or isinstance(value, bool):
                return Words(QT_TRANSLATE_NOOP("Core", "Must be a whole number."))
            if rule.lo is None or rule.hi is None:  # a programming error in a section dataclass
                raise TypeError("int settings need both lo and hi bounds")
            if not rule.lo <= value <= rule.hi:
                text = QT_TRANSLATE_NOOP("Core", "Must be between {lo} and {hi}.")
                return Words.of(text, lo=rule.lo, hi=rule.hi)
            return None
        case "choice":
            if value not in rule.choices:
                text = QT_TRANSLATE_NOOP("Core", "Must be one of: {choices}.")
                return Words.of(text, choices=", ".join(rule.choices))
            return None
        case "str":
            if not isinstance(value, str):
                return Words(QT_TRANSLATE_NOOP("Core", "Must be text."))
            if rule.url_schemes and value:
                scheme, sep, _ = value.partition("://")
                if not sep or scheme.lower() not in rule.url_schemes:
                    text = QT_TRANSLATE_NOOP("Core", "Must start with one of: {schemes}.")
                    return Words.of(text, schemes=", ".join(f"{s}://" for s in rule.url_schemes))
            return rule.check(value) if rule.check is not None else None


# --- Conversion ----------------------------------------------------------------------------------


def from_document(doc: Mapping[str, object]) -> tuple[Settings, list[str]]:
    """Build Settings from a parsed settings file, forgivingly.

    Missing sections and keys take their defaults silently. Invalid values take their default
    and add a problem line. Unknown sections and keys are ignored here; the file layer keeps them
    on disk, so options from a newer Moltrex survive a round trip through an older one.
    """
    problems: list[str] = []
    sections: dict[str, object] = {}
    for name, cls in SECTIONS.items():
        raw = doc.get(name, {})
        if not isinstance(raw, Mapping):
            problems.append(f"[{name}] should be a section of options; using defaults for it")
            raw = {}
        raw = cast(Mapping[str, object], raw)
        values: dict[str, object] = {}
        for f in fields(cls):
            if f.name not in raw:
                continue
            value = raw[f.name]
            why = _why_invalid(cast(Rule, f.metadata["rule"]), value)
            if why is None:
                values[f.name] = value
            else:
                problems.append(
                    f"{name}.{f.name} = {value!r} is refused ({why}); "
                    f"using the default ({f.default!r})"
                )
        sections[name] = cls(**values)
    return Settings(**sections), problems  # pyright: ignore[reportArgumentType]


def to_document(settings: Settings) -> dict[str, dict[str, Value]]:
    """Settings as plain nested dicts, in file order, ready to write as TOML."""
    return {
        name: {f.name: getattr(getattr(settings, name), f.name) for f in fields(cls)}
        for name, cls in SECTIONS.items()
    }


def with_changes(settings: Settings, changes: Mapping[str, Mapping[str, object]]) -> Settings:
    """Return a copy of `settings` with `changes` applied, e.g. {"speed": {"limit_kib_per_s": 500}}.

    All-or-nothing: if any change is invalid (or names an unknown option), nothing is applied and
    InvalidSettingError lists every problem at once, so a form can highlight all bad fields.
    """
    problems: list[str] = []
    updated: dict[str, object] = {}
    for section, section_changes in changes.items():
        if section not in SECTIONS:
            problems.append(f"there is no [{section}] section")
            continue
        current = getattr(settings, section)
        accepted: dict[str, object] = {}
        for key, value in section_changes.items():
            try:
                rule = rule_for(section, key)
            except KeyError:
                problems.append(f"{section}.{key} is not a setting")
                continue
            why = _why_invalid(rule, value)
            if why is None:
                accepted[key] = value
            else:
                problems.append(f"{section}.{key} = {value!r} is refused ({why})")
        updated[section] = replace(current, **accepted)
    if problems:
        raise InvalidSettingError(problems)
    return replace(settings, **updated)  # pyright: ignore[reportArgumentType]
