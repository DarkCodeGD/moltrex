# SPDX-License-Identifier: GPL-3.0-or-later
"""The window's size between runs (geometry.py): forgiving to read, safe to write."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from moltrex.ui.geometry import WindowSize, default_file, load, save


@pytest.mark.linux  # the XDG layout; Windows keeps state under AppData
def test_it_lives_in_the_state_folder(isolated_home: Path) -> None:
    assert default_file() == isolated_home / ".local/state/moltrex/window.json"


def test_a_saved_size_comes_back(tmp_path: Path) -> None:
    path = tmp_path / "state" / "window.json"  # its folder doesn't exist yet
    save(path, WindowSize(1100, 750, maximized=True))
    assert load(path) == WindowSize(1100, 750, maximized=True)
    assert not path.with_name("window.json.tmp").exists()  # written whole, then renamed


@pytest.mark.parametrize(
    "text",
    [
        "",  # cut short
        "{not json",
        "[1100, 750]",  # not an object
        '{"width": "1100", "height": 750}',  # not numbers
        '{"width": 1100.5, "height": 750}',
        '{"width": true, "height": 750}',  # a bool is an int in Python, not a size
        '{"width": 0, "height": 750}',
        '{"width": -5, "height": 750}',
        '{"height": 750}',
    ],
)
def test_a_file_not_worth_using_gives_the_default_size(tmp_path: Path, text: str) -> None:
    path = tmp_path / "window.json"
    path.write_text(text, encoding="utf-8")
    assert load(path) == WindowSize()


def test_no_file_is_the_default_size_without_a_word(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    assert load(tmp_path / "missing.json") == WindowSize(1360, 820, maximized=False)
    assert caplog.records == []  # the first run isn't a problem


def test_only_a_real_true_means_maximized(tmp_path: Path) -> None:
    path = tmp_path / "window.json"
    path.write_text(json.dumps({"width": 900, "height": 600, "maximized": "yes"}), encoding="utf-8")
    assert load(path) == WindowSize(900, 600, maximized=False)


def test_a_failed_save_is_logged_never_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocked = tmp_path / "window.json"
    blocked.mkdir()  # a folder where the file should go: the rename fails
    save(blocked, WindowSize())
    assert "Couldn't save the window's size" in caplog.text
