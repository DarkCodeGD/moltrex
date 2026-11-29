# SPDX-License-Identifier: GPL-3.0-or-later
"""The app-menu launcher for a run from source, in the test's throwaway HOME."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from moltrex.platform import desktop_entry
from tests.platform.desktop import exec_args, keys

ROOT = Path(__file__).resolve().parents[2]
ICONS = ROOT / "data" / "icons" / "hicolor"


def data_home() -> Path:
    return Path(os.environ["XDG_DATA_HOME"])


def test_it_lands_in_the_menu_with_its_icons(isolated_home: Path) -> None:
    command = ["/home/me/Vibe Coded Apps/moltrex/.venv/bin/python", "-m", "moltrex"]
    written = desktop_entry.install_launcher(command, ICONS)
    entry = data_home() / "applications" / "moltrex.desktop"
    assert entry in written
    found = keys(entry)
    assert found["Name"] == "Moltrex (dev)"
    assert found["Icon"] == "moltrex"
    assert found["StartupWMClass"] == "moltrex"  # the window's desktop file name
    assert found["Categories"] == "Network;FileTransfer;Qt;"
    assert exec_args(entry) == [*command, "%U"]  # links from other apps come along
    assert found["Exec"].endswith(" %U")  # a field code, not escaped to %%U
    for size in ("16x16", "256x256", "scalable", "symbolic"):
        assert any((data_home() / "icons" / "hicolor" / size / "apps").iterdir())
    icon = data_home() / "icons" / "hicolor" / "48x48" / "apps" / "moltrex.png"
    assert icon.read_bytes() == (ICONS / "48x48" / "apps" / "moltrex.png").read_bytes()


def test_installing_again_replaces_it(isolated_home: Path) -> None:
    desktop_entry.install_launcher(["/old/python"], ICONS)
    desktop_entry.install_launcher(["/new/python"], ICONS)
    entry = desktop_entry.launcher_path()
    assert exec_args(entry) == ["/new/python", "%U"]
    assert [p.name for p in entry.parent.iterdir()] == ["moltrex.desktop"]  # no temp files


def test_remove_takes_out_exactly_what_it_put_in(isolated_home: Path) -> None:
    other = data_home() / "icons" / "hicolor" / "48x48" / "apps" / "firefox.png"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"not ours")
    written = desktop_entry.install_launcher(["/bin/python"], ICONS)
    removed = desktop_entry.remove_launcher(ICONS)
    assert sorted(removed) == sorted(written)
    assert not any(p.exists() for p in written)
    assert other.read_bytes() == b"not ours"
    assert desktop_entry.remove_launcher(ICONS) == []  # already gone: fine


def test_remove_leaves_a_launcher_it_didnt_write(isolated_home: Path) -> None:
    entry = desktop_entry.launcher_path()
    entry.parent.mkdir(parents=True)
    entry.write_text("[Desktop Entry]\nName=Moltrex\nExec=moltrex\n", encoding="utf-8")
    assert entry not in desktop_entry.remove_launcher(ICONS)
    assert entry.exists()
    entry.write_bytes(b"\xff\xfe")  # unreadable: not ours either
    assert entry not in desktop_entry.remove_launcher(ICONS)
    assert entry.exists()


def test_a_relative_data_home_is_ignored(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", "relative/share")
    assert desktop_entry.launcher_path() == (
        Path.home() / ".local" / "share" / "applications" / "moltrex.desktop"
    )


def test_the_script_installs_and_removes(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "install_dev_launcher", ROOT / "scripts" / "install_dev_launcher.py"
    )
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    ran: list[list[str]] = []
    monkeypatch.setattr(script.subprocess, "run", lambda cmd, **kw: ran.append(cmd))
    assert script.main([]) == 0
    entry = desktop_entry.launcher_path()
    assert exec_args(entry) == [sys.executable, "-m", "moltrex", "%U"]
    assert "Moltrex (dev) is in your app menu now." in capsys.readouterr().out
    assert script.main(["--remove"]) == 0
    assert not entry.exists()
    assert all(cmd[0] in ("kbuildsycoca6", "update-desktop-database") for cmd in ran)
