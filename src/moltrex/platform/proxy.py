# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's proxy, for the "Same as the desktop" setting (D25, D49; golden rule 8).

Where it comes from, first match wins:

1. **KDE Plasma** (System Settings → Network → Proxy), saved in `kioslaverc`'s
   `[Proxy Settings]` group:

   ===========  ==========================================================================
   ProxyType    meaning
   ===========  ==========================================================================
   0            "No proxy": final, the environment isn't consulted
   1            manual: `httpProxy`, `httpsProxy`, `socksProxy` hold `scheme://host port`
   2, 3         a proxy script (PAC) or auto-detection (WPAD): not supported, see below
   4            "Use system proxy configuration": the keys hold the NAMES of variables
   missing      Plasma was never told: fall through to the environment
   ===========  ==========================================================================

   `NoProxyFor` lists the addresses reached directly (`ReversedException=true` flips it: only
   those go through the proxy).
2. **The environment**: `https_proxy`, `http_proxy`, `all_proxy` and `no_proxy`, lowercase
   first, as curl reads them.

A proxy script (PAC) would need a JavaScript engine for one setting; Moltrex reads the
environment instead and, failing that, connects directly. `describe()` says so in Settings, so
nobody is surprised. GNOME's settings come with the rest of GNOME in Phase 10 (D16).

Everything is read fresh on every call, which is a small file read per download start: a
change in System Settings applies to the next download without restarting Moltrex.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from moltrex.core.redact import redact_url

KDE_FILE = "kioslaverc"
_KDE_GROUP = "[Proxy Settings]"
_SCRIPT_TYPES = frozenset({"2", "3"})
# KIO writes "http://proxy.example 8080": the port after a space. "host:port" is accepted too.
_SPACED_PORT = re.compile(r"^(?P<addr>\S+)\s+(?P<port>\d{1,5})$")


@dataclass(frozen=True, slots=True)
class SystemProxy:
    """What the desktop says, already read. `source` names where it came from, for Settings."""

    http: str = ""
    https: str = ""
    socks: str = ""
    no_proxy: tuple[str, ...] = ()
    reversed: bool = False  # KDE's "use the proxy only for these addresses"
    source: str = "none"  # "kde" | "env" | "none"
    script: bool = False  # the desktop uses a proxy script, which Moltrex can't run

    def for_url(self, url: str) -> str | None:
        """The proxy for a download from `url`, or None to connect directly."""
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        listed = _matches(host, self.no_proxy)
        if listed != self.reversed:  # on the "no proxy" list (or off a reversed one)
            return None
        chosen = self.https if parts.scheme == "https" else self.http
        return chosen or self.socks or None

    @property
    def any(self) -> bool:
        return bool(self.http or self.https or self.socks)


def read(*, env: Mapping[str, str] | None = None, config_home: Path | None = None) -> SystemProxy:
    """The desktop's proxy (see the module docstring). Never raises."""
    env = os.environ if env is None else env
    if _on_kde(env):
        kde = _read_kde(config_home or _config_home(env), env)
        if kde is not None:
            return kde
    return _from_env(env)


def proxy_for(url: str) -> str | None:
    """`read().for_url(url)`: the engine's `system_proxy` hook."""
    return read().for_url(url)


def describe(found: SystemProxy) -> str:
    """One plain sentence for Settings: what "Same as the desktop" uses right now."""
    if found.script and not found.any:
        return (
            "Your desktop uses a proxy script, which Moltrex can't read, so “Same as the "
            "desktop” connects directly."
        )
    if not found.any:
        return "Your desktop uses no proxy."
    shown = found.https or found.http or found.socks
    return f"Your desktop's proxy is {redact_url(shown)}."


# --- KDE -------------------------------------------------------------------------------------


def _on_kde(env: Mapping[str, str]) -> bool:
    desktops = {d.strip().upper() for d in env.get("XDG_CURRENT_DESKTOP", "").split(":")}
    return "KDE" in desktops


def _config_home(env: Mapping[str, str]) -> Path:
    return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _read_kde(config_home: Path, env: Mapping[str, str]) -> SystemProxy | None:
    try:
        text = (config_home / KDE_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None  # never set in System Settings: the environment decides
    return parse_kde(text, env)


def parse_kde(text: str, env: Mapping[str, str]) -> SystemProxy | None:
    """`[Proxy Settings]` from kioslaverc's text, or None when Plasma has no say.

    Read line by line the way KConfig does (see platform/motion.py): the last value wins, and
    a line it can't read is skipped, not fatal."""
    values: dict[str, str] = {}
    group = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            group = line.removesuffix("[$i]")
        elif group == _KDE_GROUP and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip().split("[", 1)[0]] = value.strip()
    kind = values.get("ProxyType", "")
    if kind == "0":
        return SystemProxy(source="kde")
    if kind in _SCRIPT_TYPES:
        fallback = _from_env(env)  # a PAC user often has the variables set too
        return SystemProxy(
            fallback.http,
            fallback.https,
            fallback.socks,
            fallback.no_proxy,
            source=fallback.source,
            script=True,
        )
    if kind not in ("1", "4"):
        return None

    def get(key: str) -> str:
        raw = values.get(key, "")
        return env.get(raw, "") if kind == "4" else raw  # type 4 stores variable NAMES

    return SystemProxy(
        http=_kde_url(get("httpProxy"), "http"),
        https=_kde_url(get("httpsProxy"), "http"),
        socks=_kde_url(get("socksProxy"), "socks5h"),
        no_proxy=_split(get("NoProxyFor")),
        reversed=values.get("ReversedException", "").lower() == "true",
        source="kde",
    )


def _kde_url(raw: str, default_scheme: str) -> str:
    """KIO's `scheme://host port` as a normal URL; "" for nothing usable."""
    raw = raw.strip()
    if not raw:
        return ""
    spaced = _SPACED_PORT.match(raw)
    if spaced:
        raw = f"{spaced['addr']}:{spaced['port']}"
    if "://" not in raw:
        raw = f"{default_scheme}://{raw}"
    scheme, _, rest = raw.partition("://")
    if scheme.lower() == "socks":  # KIO's name for SOCKS 5, names resolved by the proxy
        raw = f"socks5h://{rest}"
    return raw if urlsplit(raw).hostname else ""


# --- the environment -------------------------------------------------------------------------


def _from_env(env: Mapping[str, str]) -> SystemProxy:
    def var(name: str) -> str:
        return (env.get(name) or env.get(name.upper()) or "").strip()

    http, https, every = var("http_proxy"), var("https_proxy"), var("all_proxy")
    found = SystemProxy(
        http=http or every,
        https=https or every,
        no_proxy=_split(var("no_proxy")),
        source="env",
    )
    return found if found.any else SystemProxy()


# --- the "no proxy" list ---------------------------------------------------------------------


def _split(raw: str) -> tuple[str, ...]:
    return tuple(p.strip().lower() for p in re.split(r"[,\s]+", raw) if p.strip())


def _matches(host: str, patterns: tuple[str, ...]) -> bool:
    """Whether `host` is on a no_proxy-style list: `*`, a name (its subdomains too, with or
    without a leading dot or `*.`), an IP, or a network such as 10.0.0.0/8."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    for pattern in patterns:
        if pattern == "*":
            return True
        pattern = pattern.removeprefix("*").removeprefix(".")
        pattern = _without_port(pattern)
        if not pattern:
            continue
        if ip is not None:
            try:
                if ip in ipaddress.ip_network(pattern.strip("[]"), strict=False):
                    return True
            except ValueError:
                pass
            continue
        if host == pattern or host.endswith("." + pattern):
            return True
    return False


def _without_port(pattern: str) -> str:
    if pattern.startswith("["):  # [::1]:8080
        return pattern.partition("]")[0] + "]"
    if pattern.count(":") == 1:  # host:port, never an IPv6 address
        return pattern.partition(":")[0]
    return pattern
