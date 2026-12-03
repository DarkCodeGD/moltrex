# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop's proxy: KDE's setting first, then the environment (D49)."""

from __future__ import annotations

from pathlib import Path

import pytest

from moltrex.platform import proxy
from moltrex.platform.proxy import SystemProxy, describe, parse_kde, read

KDE = {"XDG_CURRENT_DESKTOP": "KDE"}


def kioslaverc(tmp_path: Path, body: str) -> Path:
    (tmp_path / proxy.KDE_FILE).write_text(body, encoding="utf-8")
    return tmp_path


def manual(**keys: str) -> str:
    lines = "\n".join(f"{k}={v}" for k, v in keys.items())
    return f"[General]\nfoo=bar\n\n[Proxy Settings]\nProxyType=1\n{lines}\n"


# --- KDE -------------------------------------------------------------------------------------


def test_kde_manual_proxies_with_kios_spaced_ports(tmp_path: Path) -> None:
    home = kioslaverc(
        tmp_path,
        manual(httpProxy="http://proxy.lan 3128", httpsProxy="http://secure.lan 8443"),
    )
    found = read(env=KDE, config_home=home)
    assert found.source == "kde"
    assert found.for_url("http://example.com/a") == "http://proxy.lan:3128"
    assert found.for_url("https://example.com/a") == "http://secure.lan:8443"


@pytest.mark.parametrize(
    ("raw", "url"),
    [
        ("socks://tor.lan 9050", "socks5h://tor.lan:9050"),  # KIO's SOCKS 5: remote names
        ("tor.lan 9050", "socks5h://tor.lan:9050"),  # no scheme on the SOCKS key
        ("socks5://tor.lan:9050", "socks5://tor.lan:9050"),  # already a normal URL: kept
    ],
)
def test_kde_socks_is_used_when_no_http_proxy_is_set(tmp_path: Path, raw: str, url: str) -> None:
    found = read(env=KDE, config_home=kioslaverc(tmp_path, manual(socksProxy=raw)))
    assert found.for_url("https://example.com/") == url


def test_kde_no_proxy_is_final_even_with_variables_set(tmp_path: Path) -> None:
    home = kioslaverc(tmp_path, "[Proxy Settings]\nProxyType=0\nhttpProxy=http://p 1\n")
    found = read(env={**KDE, "https_proxy": "http://env:1"}, config_home=home)
    assert found == SystemProxy(source="kde")
    assert found.for_url("https://example.com/") is None


def test_kde_can_point_at_environment_variables(tmp_path: Path) -> None:
    home = kioslaverc(
        tmp_path,
        "[Proxy Settings]\nProxyType=4\nhttpProxy=MY_PROXY\nhttpsProxy=MY_PROXY\n"
        "NoProxyFor=MY_NO_PROXY\n",
    )
    env = {**KDE, "MY_PROXY": "http://from-env:3128", "MY_NO_PROXY": "intranet.lan"}
    found = read(env=env, config_home=home)
    assert found.for_url("https://example.com/") == "http://from-env:3128"
    assert found.for_url("https://files.intranet.lan/") is None


def test_a_proxy_script_falls_back_to_the_environment_and_says_so(tmp_path: Path) -> None:
    home = kioslaverc(tmp_path, "[Proxy Settings]\nProxyType=2\nProxy Config Script=http://w\n")
    alone = read(env=KDE, config_home=home)
    assert alone.script and alone.for_url("https://example.com/") is None
    assert "proxy script" in describe(alone)
    helped = read(env={**KDE, "https_proxy": "http://env:3128"}, config_home=home)
    assert helped.for_url("https://example.com/") == "http://env:3128"
    assert describe(helped) == "Your desktop's proxy is http://env:3128."


def test_kde_never_set_up_means_the_environment_decides(tmp_path: Path) -> None:
    env = {**KDE, "http_proxy": "http://env:3128"}
    assert read(env=env, config_home=tmp_path).source == "env"  # no kioslaverc at all
    home = kioslaverc(tmp_path, "[General]\nfoo=bar\n")  # a kioslaverc without the group
    assert read(env=env, config_home=home).for_url("http://a.test/") == "http://env:3128"


def test_kioslaverc_is_only_read_on_kde(tmp_path: Path) -> None:
    home = kioslaverc(tmp_path, manual(httpProxy="http://kde 1"))
    found = read(env={"XDG_CURRENT_DESKTOP": "GNOME"}, config_home=home)
    assert found == SystemProxy()


def test_kde_reversed_list_proxies_only_those_addresses() -> None:
    text = manual(httpsProxy="http://p 3128", NoProxyFor="work.example", ReversedException="true")
    found = parse_kde(text, {})
    assert found is not None
    assert found.for_url("https://git.work.example/") == "http://p:3128"
    assert found.for_url("https://example.com/") is None


def test_kde_files_are_read_the_way_kconfig_reads_them() -> None:
    text = (
        "[Proxy Settings][$i]\n"  # locked by the admin: still applies
        "this line is nonsense\n"
        "ProxyType=1\n"
        "httpsProxy=http://first 1\n"
        "httpsProxy=http://last 2\n"  # the last value wins
    )
    found = parse_kde(text, {})
    assert found is not None and found.https == "http://last:2"


# --- the environment -------------------------------------------------------------------------


def test_lowercase_variables_win_and_all_proxy_fills_the_gaps() -> None:
    found = read(
        env={
            "HTTPS_PROXY": "http://upper:1",
            "https_proxy": "http://lower:1",
            "ALL_PROXY": "socks5h://all:1080",
        },
    )
    assert found.for_url("https://a.test/") == "http://lower:1"
    assert found.for_url("http://a.test/") == "socks5h://all:1080"


def test_no_variables_means_no_proxy() -> None:
    assert read(env={}) == SystemProxy()
    assert describe(read(env={})) == "Your desktop uses no proxy."


@pytest.mark.parametrize(
    ("no_proxy", "url", "direct"),
    [
        ("example.com", "https://example.com/", True),
        ("example.com", "https://cdn.example.com/", True),  # subdomains too
        (".example.com", "https://cdn.example.com/", True),
        ("*.example.com", "https://cdn.example.com/", True),
        ("example.com", "https://notexample.com/", False),  # a suffix, not a substring
        ("localhost,127.0.0.1", "http://127.0.0.1:8080/", True),
        ("10.0.0.0/8", "http://10.1.2.3/", True),
        ("10.0.0.0/8", "http://11.1.2.3/", False),
        ("example.com:8080", "https://example.com/", True),  # the port is ignored
        ("::1", "http://[::1]:8080/", True),
        ("[::1]:8080", "http://[::1]/", True),
        ("*", "https://anything.test/", True),
        ("  a.test ,  b.test ", "https://b.test/", True),
        ("", "https://a.test/", False),
    ],
)
def test_the_no_proxy_list(no_proxy: str, url: str, direct: bool) -> None:
    found = read(
        env={"https_proxy": "http://p:1", "http_proxy": "http://p:1", "no_proxy": no_proxy}
    )
    assert (found.for_url(url) is None) is direct


# --- what the app uses -----------------------------------------------------------------------


def test_settings_never_show_the_proxy_password() -> None:
    found = read(env={"https_proxy": "http://bob:hunter2@p:3128"})
    assert "hunter2" not in describe(found)
    assert found.for_url("https://a.test/") == "http://bob:hunter2@p:3128"  # the engine needs it


def test_the_engine_hook_reads_fresh_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", "http://one:1")
    assert proxy.proxy_for("http://a.test/") == "http://one:1"
    monkeypatch.setenv("http_proxy", "http://two:2")  # changed in the desktop: no restart
    assert proxy.proxy_for("http://a.test/") == "http://two:2"
