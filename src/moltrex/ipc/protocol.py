# SPDX-License-Identifier: GPL-3.0-or-later
"""The messages the app's local socket understands, protocol version 1 (D35, D59).

`docs/PROTOCOL.md` is the contract and explains every message; `docs/protocol.schema.json` is
the same contract for machines, and `tests/ipc/test_protocol_doc.py` keeps the three in step.
In short, every message is a JSON object with the protocol's major version `v` and a `type`;
a request may carry an `id`, and its reply carries that number back as `re`:

    from a second launch (D35)                       from the browser extension
    ping, show, open (no id: answered in order)      hello -> welcome (opens a session)
                                                     catch -> caught, withdraw (an event)
                                                     add -> added
                                                     get_rules, set_rules -> rules
                                                     get_status -> status
                                                     page_opened (the reply to open_page)

`parse()` turns a decoded message into one of the request types below, or raises ProtocolError
with a plain reason, an error `code` and the request's `id` (so the error reply can carry `re`).
Requests are untrusted (golden rule 5): unknown fields are ignored, but every known one is
checked here, the one place that reads past the envelope. The host stub only checks the
envelope (`envelope()`), and the app checks everything.

Cookies are secrets (golden rule 4): `Cookie.value` is left out of every repr, so a logged
request or a failing test never prints one.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, TypeGuard

from moltrex.ipc.framing import ProtocolError

VERSION = 1
ACCEPTED = (VERSION,)  # every major version this Moltrex speaks, for hello's negotiation

MAX_ID = 2**53 - 1  # JavaScript's largest exact integer: the extension numbers requests too
MAX_SIZE = 2**53 - 1  # 8 PiB; the queue's database stops at 2**63
MAX_URLS = 1000  # one request; a bigger paste can be sent in batches
MAX_URL_LENGTH = 64 * 1024  # signed CDN links run to a few KB; this is generous
MAX_TOKEN_LENGTH = 256  # compositors use UUID-sized tokens; anything longer isn't one
MAX_SHORT = 64  # types, names, versions, features, codes
MAX_FEATURES = 64
MAX_ACCEPTS = 16
MAX_DOWNLOADS = 1000
MAX_COOKIES = 1000
MAX_COOKIE_PART = 8192  # browsers cap a cookie at 4 KB; twice that is still "a cookie"
MAX_DOMAIN = 255
MAX_PATH = 4096
MAX_FILENAME = 1024
MAX_MIME = 255
MAX_HEADER_VALUE = 1024
MAX_SITES = 2000
MAX_SITE = 253  # the longest a DNS name can be
MAX_SKIP_TYPES = 200

#: The request headers a download may bring along in v1. Other names are ignored, not refused,
#: so a later extension can send more without breaking an older app (PROTOCOL.md, "What may
#: cross"). Credentials never travel as headers: cookies have their own scoped field.
HEADERS_KEPT = frozenset({"user-agent", "accept-language"})

#: What `hello` may say about the browser; anything else is logged as "other".
BROWSERS = frozenset({"firefox", "chromium"})

RULE_NAMES = (
    "when", "min_size", "skip_types", "sites", "bypass_key", "context_menu", "private_windows",
)  # fmt: skip
WHEN = frozenset({"ask", "take", "leave"})
SITE_MODES = frozenset({"always", "never"})
BYPASS_KEYS = frozenset({"alt", "shift", "ctrl+alt", "none"})
_SKIP_TYPE = re.compile(r"[a-z0-9][a-z0-9+_-]{0,31}")


# --- what a download brings with it ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cookie:
    """One cookie the browser would send to the download's address (PROTOCOL.md)."""

    name: str
    value: str = field(repr=False)  # a secret: never in a repr, a log line or a test failure
    domain: str
    path: str = "/"
    secure: bool = False
    http_only: bool = False
    host_only: bool = False
    expires: float | None = None  # Unix seconds; None = a session cookie


@dataclass(frozen=True, slots=True)
class Download:
    """The download descriptor `catch` and `add` carry."""

    url: str
    final_url: str | None = None
    referrer: str | None = None
    page_url: str | None = None
    filename: str | None = None  # the browser's suggestion: untrusted, cleaned later (D29)
    mime: str | None = None
    size: int | None = None
    private: bool = False
    cookies: tuple[Cookie, ...] = field(default=(), repr=False)
    headers: tuple[tuple[str, str], ...] = ()  # only HEADERS_KEPT, lower-case names


# --- requests --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ping:
    id: int | None = None


@dataclass(frozen=True, slots=True)
class Show:
    activation_token: str = ""  # "" = none: the window still comes forward where allowed
    id: int | None = None


@dataclass(frozen=True, slots=True)
class Open:
    urls: tuple[str, ...]
    id: int | None = None


@dataclass(frozen=True, slots=True)
class Hello:
    id: int
    version: int  # the highest version both sides speak
    client: str
    client_version: str = ""
    browser: str = "other"
    features: frozenset[str] = frozenset()
    start: bool = False  # may the host start Moltrex? (the host reads it; the app ignores it)


@dataclass(frozen=True, slots=True)
class Catch:
    id: int
    download: Download


@dataclass(frozen=True, slots=True)
class Withdraw:
    catch: int  # the id of the catch the user cancelled in the browser


@dataclass(frozen=True, slots=True)
class Add:
    id: int
    downloads: tuple[Download, ...]


@dataclass(frozen=True, slots=True)
class GetRules:
    id: int


@dataclass(frozen=True, slots=True)
class SetRules:
    id: int
    changes: Mapping[str, object]  # shape-checked here; the settings model checks the values


@dataclass(frozen=True, slots=True)
class GetStatus:
    id: int


@dataclass(frozen=True, slots=True)
class PageOpened:
    re: int
    ok: bool


@dataclass(frozen=True, slots=True)
class Failed:
    """An `error` reply to a request the app sent (so far only `open_page`)."""

    re: int
    code: str
    message: str


Request = (
    Ping | Show | Open | Hello | Catch | Withdraw | Add | GetRules | SetRules | GetStatus
    | PageOpened | Failed
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Envelope:
    """What every message has, checked without reading any further (the host's whole job)."""

    v: int
    type: str
    id: int | None
    re: int | None


# --- reading -----------------------------------------------------------------------------------


def envelope(message: Mapping[str, Any]) -> Envelope:
    """Check the fields every message shares, or raise ProtocolError."""
    version = message.get("v")
    if not _is_int(version) or version < 1:
        raise ProtocolError('missing protocol version "v"')
    kind = message.get("type")
    if not isinstance(kind, str) or not 0 < len(kind) <= MAX_SHORT:
        raise ProtocolError(f"unknown message type {kind!r}"[:200], code="unsupported")
    ident = _optional_id(message, "id")
    return Envelope(version, kind, ident, _optional_id(message, "re"))


def parse(message: Mapping[str, Any]) -> Request:
    """A decoded message -> a request, or ProtocolError with a plain reason, a code and the
    request's id (`.re`), so the error reply can say which request it answers."""
    try:
        head = envelope(message)
    except ProtocolError as exc:
        exc.re = _id_or_none(message.get("id"))
        raise
    try:
        return _parse(head, message)
    except ProtocolError as exc:
        exc.re = head.id
        raise


def _parse(head: Envelope, m: Mapping[str, Any]) -> Request:
    if head.type == "hello":
        return _hello(head, m)  # the one message a newer version may send: it negotiates
    if head.v != VERSION:
        raise ProtocolError(
            f"protocol version {head.v} isn't supported (this Moltrex speaks {VERSION})",
            code="version",
        )
    match head.type:
        case "ping":
            return Ping(head.id)
        case "show":
            return Show(_token(m.get("activation_token")), head.id)
        case "open":
            return Open(_urls(m.get("urls")), head.id)
        case "catch":
            return Catch(_required_id(head), _download(m.get("download"), "download"))
        case "withdraw":
            return Withdraw(_int_id(m.get("catch"), '"catch"'))
        case "add":
            return Add(_required_id(head), _downloads(m.get("downloads")))
        case "get_rules":
            return GetRules(_required_id(head))
        case "set_rules":
            return SetRules(_required_id(head), _rule_changes(m.get("changes")))
        case "get_status":
            return GetStatus(_required_id(head))
        case "page_opened":
            return PageOpened(_required_re(head), _bool(m.get("ok"), '"ok"'))
        case "error" if head.re is not None:
            code = _short_text(m.get("code"), '"code"') or "failed"
            return Failed(head.re, code, _text(m.get("message"), '"message"', 4096))
        case other:
            raise ProtocolError(f"unknown message type {other!r}", code="unsupported")


def _hello(head: Envelope, m: Mapping[str, Any]) -> Hello:
    ident = _required_id(head)
    items = _list(m.get("accepts"), '"accepts"', limit=MAX_ACCEPTS, empty_ok=False)
    versions = [x for x in items if _is_int(x) and x >= 1]
    if len(versions) != len(items):
        raise ProtocolError('"accepts" must list protocol versions (whole numbers from 1)')
    common = [v for v in ACCEPTED if v in versions]
    if not common:
        ours = ", ".join(str(v) for v in ACCEPTED)
        theirs = ", ".join(str(v) for v in sorted(set(versions)))
        advice = "Update Moltrex." if min(versions) > max(ACCEPTED) else "Update the extension."
        raise ProtocolError(
            f"This Moltrex speaks protocol version {ours}; the extension needs {theirs}. {advice}",
            code="version",
        )
    client = _short_text(m.get("client"), '"client"')
    if not client:
        raise ProtocolError('"client" must name the client')
    browser = m.get("browser")
    return Hello(
        id=ident,
        version=max(common),
        client=client,
        client_version=_short_text(m.get("client_version"), '"client_version"'),
        browser=browser if isinstance(browser, str) and browser in BROWSERS else "other",
        features=_features(m.get("features")),
        start=_bool(m.get("start", False), '"start"'),
    )


# --- fields --------------------------------------------------------------------------------------


def _is_int(value: object) -> TypeGuard[int]:
    return type(value) is int  # a bool is an int in Python, not on this wire


def _id_or_none(value: object) -> int | None:
    return value if _is_int(value) and 1 <= value <= MAX_ID else None


def _int_id(value: object, name: str) -> int:
    if not _is_int(value) or not 1 <= value <= MAX_ID:
        raise ProtocolError(f"{name} must be a whole number from 1 to {MAX_ID}")
    return value


def _optional_id(message: Mapping[str, Any], key: str) -> int | None:
    value = message.get(key)
    return None if value is None else _int_id(value, f'"{key}"')


def _required_id(head: Envelope) -> int:
    if head.id is None:
        raise ProtocolError(f'"{head.type}" is a request: it needs an "id"')
    return head.id


def _required_re(head: Envelope) -> int:
    if head.re is None:
        raise ProtocolError(f'"{head.type}" is a reply: it needs "re"')
    return head.re


def _bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError(f"{name} must be true or false")
    return value


def _text(value: object, name: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ProtocolError(f"{name} must be a string")
    if len(value) > limit:
        raise ProtocolError(f"{name} is too long (the limit is {limit} characters)")
    return _whole(value, name)


def _whole(value: str, name: str) -> str:
    """JSON can spell half a character (`"\\ud83d"`, a lone UTF-16 surrogate). No file, database
    or reply can hold it, so it stops here."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ProtocolError(f"{name} isn't valid text") from None
    return value


def _short_text(value: object, name: str) -> str:
    return "" if value is None else _text(value, name, MAX_SHORT)


def _optional_text(value: object, name: str, limit: int) -> str | None:
    return None if value is None else _text(value, name, limit)


def _url(value: object, name: str) -> str:
    url = _text(value, name, MAX_URL_LENGTH)
    if not url.strip():
        raise ProtocolError(f"{name} must not be empty")
    return url


def _optional_url(value: object, name: str) -> str | None:
    return None if value is None else _url(value, name)


def _list(value: object, name: str, *, limit: int, empty_ok: bool = True) -> list[object]:
    if not isinstance(value, list) or (not empty_ok and not value):
        raise ProtocolError(f"{name} must be a {'' if empty_ok else 'non-empty '}list")
    items: list[object] = list(value)  # pyright: ignore[reportUnknownArgumentType]
    if len(items) > limit:
        raise ProtocolError(f"{name} has too many items (the limit is {limit})")
    return items


def _object(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ProtocolError(f"{name} must be an object")
    return value  # pyright: ignore[reportUnknownVariableType]


def _features(value: object) -> frozenset[str]:
    if value is None:
        return frozenset()
    items = _list(value, '"features"', limit=MAX_FEATURES)
    return frozenset(_text(x, "a feature", MAX_SHORT) for x in items)


def _urls(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ProtocolError('"urls" must be a non-empty list')
    items: list[object] = list(value)  # pyright: ignore[reportUnknownArgumentType]
    if len(items) > MAX_URLS:
        raise ProtocolError(f"too many URLs in one message (the limit is {MAX_URLS})")
    urls: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ProtocolError("every URL must be a non-empty string")
        if len(item) > MAX_URL_LENGTH:
            raise ProtocolError(f"a URL is too long (the limit is {MAX_URL_LENGTH} characters)")
        urls.append(_whole(item, "a URL").strip())
    return tuple(urls)


def valid_token(value: object) -> TypeGuard[str]:
    """An activation token is opaque, but it goes into the environment, so only short runs of
    visible ASCII are accepted: no spaces, no control characters, no "=" tricks."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_TOKEN_LENGTH
        and all("!" <= c <= "~" and c != "=" for c in value)
    )


def _token(value: object) -> str:
    if value is None:
        return ""
    if not valid_token(value):
        raise ProtocolError('"activation_token" must be a short string of visible characters')
    return value


def _downloads(value: object) -> tuple[Download, ...]:
    items = _list(value, '"downloads"', limit=MAX_DOWNLOADS, empty_ok=False)
    return tuple(_download(item, f"download {n}") for n, item in enumerate(items, 1))


def _download(value: object, name: str) -> Download:
    d = _object(value, name)
    size = d.get("size")
    if size is not None and (not _is_int(size) or not 0 <= size <= MAX_SIZE):
        raise ProtocolError(f'"size" in {name} must be a whole number of bytes or null')
    cookies = _list(d.get("cookies", []), f'"cookies" in {name}', limit=MAX_COOKIES)
    return Download(
        url=_url(d.get("url"), f'"url" in {name}'),
        final_url=_optional_url(d.get("final_url"), f'"final_url" in {name}'),
        referrer=_optional_url(d.get("referrer"), f'"referrer" in {name}'),
        page_url=_optional_url(d.get("page_url"), f'"page_url" in {name}'),
        filename=_optional_text(d.get("filename"), f'"filename" in {name}', MAX_FILENAME),
        mime=_optional_text(d.get("mime"), f'"mime" in {name}', MAX_MIME),
        size=size,
        private=_bool(d.get("private", False), f'"private" in {name}'),
        cookies=tuple(_cookie(c, f"a cookie in {name}") for c in cookies),
        headers=_headers(d.get("headers", {}), f'"headers" in {name}'),
    )


def _cookie(value: object, name: str) -> Cookie:
    c = _object(value, name)
    cookie_name = _text(c.get("name"), f'"name" of {name}', MAX_COOKIE_PART)
    if not cookie_name:
        raise ProtocolError(f'"name" of {name} must not be empty')
    domain = _text(c.get("domain"), f'"domain" of {name}', MAX_DOMAIN)
    if not domain:
        raise ProtocolError(f'"domain" of {name} must not be empty')
    return Cookie(
        name=cookie_name,
        value=_text(c.get("value"), f'"value" of {name}', MAX_COOKIE_PART),
        domain=domain,
        path=_text(c.get("path", "/"), f'"path" of {name}', MAX_PATH),
        secure=_bool(c.get("secure"), f'"secure" of {name}'),
        http_only=_bool(c.get("http_only"), f'"http_only" of {name}'),
        host_only=_bool(c.get("host_only"), f'"host_only" of {name}'),
        expires=_expires(c.get("expires"), name),
    )


def _expires(value: object, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        with contextlib.suppress(OverflowError):  # a whole number of 300+ digits
            return float(value)
    raise ProtocolError(f'"expires" of {name} must be Unix seconds or null')


def _headers(value: object, name: str) -> tuple[tuple[str, str], ...]:
    headers = _object(value, name)
    kept: list[tuple[str, str]] = []
    for key, text in headers.items():
        if key.lower() not in HEADERS_KEPT:
            continue  # ignored, not refused: a later extension may send more
        kept.append((key.lower(), _text(text, f'"{key}" in {name}', MAX_HEADER_VALUE)))
    return tuple(sorted(kept))


def _rule_changes(value: object) -> Mapping[str, object]:
    """The shape of a `set_rules` change. Whether a value is *allowed* (a site that's really a
    site, a size that's sane) is the settings model's call, like every other setting (D19)."""
    changes = _object(value, '"changes"')
    if not changes:
        raise ProtocolError('"changes" must change at least one rule')
    for key in changes:
        if key not in RULE_NAMES:
            raise ProtocolError(
                f"unknown rule {key!r}"[:200], code="invalid", field=key[:MAX_SHORT]
            )
    checked: dict[str, object] = {}
    for key, rule in changes.items():
        try:
            checked[key] = _rule(key, rule)
        except ProtocolError as exc:
            raise ProtocolError(str(exc), code="invalid", field=key) from None
    return checked


def _rule(key: str, value: object) -> object:
    match key:
        case "when":
            return _choice(value, WHEN, '"when"')
        case "min_size":
            if not _is_int(value) or value < 0:
                raise ProtocolError('"min_size" must be a whole number of bytes, 0 or more')
            return value
        case "skip_types":
            items = _list(value, '"skip_types"', limit=MAX_SKIP_TYPES)
            if not all(isinstance(t, str) and _SKIP_TYPE.fullmatch(t) for t in items):
                raise ProtocolError(
                    '"skip_types" must be file extensions: lower case, without the dot'
                )
            return tuple(items)
        case "sites":
            return tuple(_site(s) for s in _list(value, '"sites"', limit=MAX_SITES))
        case "bypass_key":
            return _choice(value, BYPASS_KEYS, '"bypass_key"')
        case _:  # context_menu, private_windows
            return _bool(value, f'"{key}"')


def _site(value: object) -> tuple[str, str]:
    s = _object(value, "a site rule")
    site = _text(s.get("site"), '"site"', MAX_SITE)
    if not site:
        raise ProtocolError('"site" must not be empty')
    return site, _choice(s.get("mode"), SITE_MODES, '"mode"')


def _choice(value: object, allowed: frozenset[str], name: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ProtocolError(f"{name} must be one of: {', '.join(sorted(allowed))}")
    return value


# --- writing --------------------------------------------------------------------------------------


def reply(kind: str, *, re: int | None = None, **fields: object) -> dict[str, object]:
    """A message to send: a reply when `re` is given, an event otherwise."""
    message: dict[str, object] = {"v": VERSION, "type": kind}
    if re is not None:
        message["re"] = re
    message.update(fields)
    return message


def error(
    message: str, *, code: str = "bad_request", re: int | None = None, **fields: object
) -> dict[str, object]:
    return reply("error", re=re, code=code, message=message, **fields)


def error_for(exc: ProtocolError) -> dict[str, object]:
    """The error reply a refused request gets."""
    extra: dict[str, object] = {}
    if exc.field is not None:
        extra["field"] = exc.field
    if exc.code == "version":
        extra["accepts"] = list(ACCEPTED)
    return error(str(exc), code=exc.code, re=exc.re, **extra)
