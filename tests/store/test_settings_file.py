# SPDX-License-Identifier: GPL-3.0-or-later
"""settings.toml on disk: atomic, private, keeps comments and unknown keys, survives breakage."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from moltrex.core.settings import CURRENT_SCHEMA_VERSION, Settings, with_changes
from moltrex.store.settings_file import SettingsFile


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "cfg" / "settings.toml"


def test_missing_file_gives_defaults_and_creates_nothing(path: Path) -> None:
    assert SettingsFile(path).load() == (Settings(), [])
    assert not path.exists()


def test_save_then_load_round_trips(path: Path) -> None:
    custom = with_changes(
        Settings(), {"downloads": {"max_simultaneous": 6}, "proxy": {"mode": "none"}}
    )
    SettingsFile(path).save(custom)
    assert SettingsFile(path).load() == (custom, [])


def test_fresh_file_is_documented(path: Path) -> None:
    SettingsFile(path).save(Settings())
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Moltrex settings.")
    assert f"schema_version = {CURRENT_SCHEMA_VERSION}" in text
    assert "[connections]" in text
    assert "# Connections used to speed up one download." in text  # help text above the key


def test_save_keeps_user_comments_unknown_keys_and_sections(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text(
        "schema_version = 1\n"
        "\n"
        "# my notes: the NAS is slow, keep this low\n"
        "[downloads]\n"
        "max_simultaneous = 2  # don't raise, router dies\n"
        "future_option = 'from Moltrex 9'\n"
        "\n"
        "[my_plugin]\n"
        "colour = 'teal'\n",
        encoding="utf-8",
    )
    f = SettingsFile(path)
    settings, problems = f.load()
    assert problems == [] and settings.downloads.max_simultaneous == 2
    f.save(with_changes(settings, {"speed": {"limit_kib_per_s": 900}}))
    text = path.read_text(encoding="utf-8")
    for kept in [
        "# my notes: the NAS is slow, keep this low",
        "max_simultaneous = 2  # don't raise, router dies",
        "future_option = 'from Moltrex 9'",
        "[my_plugin]",
        "colour = 'teal'",
    ]:
        assert kept in text, kept
    assert SettingsFile(path).load()[0].speed.limit_kib_per_s == 900


def test_bad_values_are_reported_but_the_rest_loads(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("[connections]\nper_download = 500\nretries = 3\n", encoding="utf-8")
    settings, problems = SettingsFile(path).load()
    assert settings.connections.retries == 3
    assert settings.connections.per_download == 8
    assert len(problems) == 1 and "between 1 and 32" in problems[0]


def test_broken_file_is_moved_aside_never_overwritten(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("[downloads\nmax_simultaneous = ", encoding="utf-8")  # invalid TOML
    f = SettingsFile(path)
    settings, problems = f.load()
    assert settings == Settings()
    assert len(problems) == 1 and "couldn't be read" in problems[0]
    broken = list(path.parent.glob("settings.toml.broken-*"))
    assert (
        len(broken) == 1
        and broken[0].read_text(encoding="utf-8") == "[downloads\nmax_simultaneous = "
    )
    assert not path.exists()
    f.save(settings)  # saving afterwards writes a fresh file and leaves the broken copy alone
    assert path.exists() and broken[0].exists()


def test_newer_file_loads_known_options_and_keeps_its_version(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text(
        "schema_version = 99\n[speed]\nlimit_kib_per_s = 100\nturbo = true\n", encoding="utf-8"
    )
    f = SettingsFile(path)
    settings, problems = f.load()
    assert settings.speed.limit_kib_per_s == 100
    assert any("newer Moltrex" in p for p in problems)
    f.save(settings)
    text = path.read_text(encoding="utf-8")
    assert "schema_version = 99" in text and "turbo = true" in text


def test_invalid_schema_version_is_reported(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text('schema_version = "one"\n', encoding="utf-8")
    _, problems = SettingsFile(path).load()
    assert any("schema_version" in p for p in problems)


def test_failed_write_leaves_the_old_file_intact(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f = SettingsFile(path)
    f.save(with_changes(Settings(), {"downloads": {"max_simultaneous": 4}}))
    before = path.read_text(encoding="utf-8")

    def boom(self: Path, target: Path) -> None:
        raise OSError("disk yanked out mid-save")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(OSError, match="mid-save"):
        f.save(with_changes(Settings(), {"downloads": {"max_simultaneous": 9}}))
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before  # old version untouched
    assert [p.name for p in path.parent.iterdir()] == ["settings.toml"]  # no temp file left


@pytest.mark.linux
def test_settings_file_is_private(path: Path) -> None:
    SettingsFile(path).save(Settings())  # may later hold a proxy URL with a password
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
