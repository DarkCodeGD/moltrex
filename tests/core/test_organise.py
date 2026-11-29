# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto-organise rules: which per-type folder a finished file goes into (D30)."""

from __future__ import annotations

import pytest

from moltrex.core.organise import CATEGORIES, DEFAULT_RULES, FOLDERS, OTHER, OrganiseRules
from moltrex.core.settings import (
    InvalidSettingError,
    Settings,
    from_document,
    to_document,
    with_changes,
)


@pytest.mark.parametrize(
    ("name", "folder"),
    [
        ("Fedora-KDE-Live-41.iso", "Disk images"),
        ("holiday.MP4", "Videos"),
        ("IMG_2041.JPG", "Pictures"),
        ("album.flac", "Music"),
        ("thesis.pdf", "Documents"),
        ("linux-6.12.tar.xz", "Archives"),
        ("backup.TAR.GZ", "Archives"),
        ("weird.tar.zst", "Archives"),
        ("moltrex-1.0.x86_64.rpm", "Programs"),
        ("app.AppImage", "Programs"),
        ("llama-3-8b.Q4_K_M.gguf", "Models"),
        ("model.safetensors", "Models"),
        ("README", OTHER),
        ("data.bin", OTHER),  # ambiguous on purpose: firmware, model weights, game data...
        ("notes v2.final draft", OTHER),
    ],
)
def test_default_rules(name: str, folder: str) -> None:
    assert DEFAULT_RULES.folder_for(name) == folder


def test_user_lists_are_read_forgivingly() -> None:
    rules = OrganiseRules.from_lists({"videos": " .MKV, mp4,,webm ", "music": "mkv ogg"})
    assert rules.folder_for("a.mkv") == "Videos"  # listed twice: the first category wins
    assert rules.folder_for("a.ogg") == "Music"
    assert rules.folder_for("a.webm") == "Videos"
    assert rules.folder_for("a.pdf") == OTHER  # documents wasn't given: no rules for it


def test_a_double_extension_can_have_its_own_rule() -> None:
    rules = OrganiseRules.from_lists({"programs": "tar.gz", "archives": "gz"})
    assert rules.folder_for("game-installer.tar.gz") == "Programs"  # the whole extension first
    assert rules.folder_for("log.gz") == "Archives"


def test_a_double_extension_without_its_own_rule_follows_its_last_part() -> None:
    rules = OrganiseRules.from_lists({"archives": "gz xz"})  # the user listed no tar.* forms
    assert rules.folder_for("linux.tar.xz") == "Archives"
    assert rules.folder_for("BACKUP.TAR.GZ") == "Archives"


def test_unknown_keys_and_empty_entries_are_ignored() -> None:
    rules = OrganiseRules.from_lists({"spaceships": "fly", "videos": ". , ."})
    assert rules.by_extension == {}


def test_the_rules_are_user_settings() -> None:
    changed = with_changes(Settings(), {"organise": {"documents": "pdf odt kdbx"}})
    assert changed.organise.rules().folder_for("passwords.kdbx") == "Documents"
    assert changed.organise.rules().folder_for("old.docx") == OTHER  # the user's list replaced ours
    assert Settings().organise.rules() == DEFAULT_RULES


def test_the_rules_round_trip_through_settings_toml() -> None:
    changed = with_changes(Settings(), {"organise": {"models": "gguf pt"}})
    doc = to_document(changed)
    assert set(doc["organise"]) == set(FOLDERS)
    assert from_document(doc) == (changed, [])


def test_a_list_must_be_text() -> None:
    with pytest.raises(InvalidSettingError):
        with_changes(Settings(), {"organise": {"videos": 3}})


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Fedora.iso", "disk_images"),
        ("clip.webm", "videos"),
        ("README", "other"),
        ("x.qq", "other"),
    ],
)
def test_a_files_category_is_its_folder_in_the_uis_words(name: str, key: str) -> None:
    assert DEFAULT_RULES.category_for(name) == key
    assert CATEGORIES[key] == DEFAULT_RULES.folder_for(name)


def test_every_folder_is_a_category_and_other_comes_last() -> None:
    assert list(CATEGORIES) == [*FOLDERS, "other"]
    assert CATEGORIES["other"] == OTHER
