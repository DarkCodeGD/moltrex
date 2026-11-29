# SPDX-License-Identifier: GPL-3.0-or-later
"""Start on login: the XDG autostart entry, in the test's throwaway HOME (never the real one)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from moltrex.platform import autostart


def entry() -> Path:
    return Path(os.environ["XDG_CONFIG_HOME"]) / "autostart" / "moltrex.desktop"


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


def test_off_until_switched_on_then_off_again(isolated_home: Path) -> None:
    assert autostart.entry_path() == entry()
    assert not autostart.is_enabled()
    autostart.enable(["/usr/bin/moltrex"])
    assert autostart.is_enabled()
    text = entry().read_text(encoding="utf-8")
    assert text.startswith("[Desktop Entry]\nType=Application\nName=Moltrex\n")
    assert "Exec=/usr/bin/moltrex --background\n" in text  # it waits in the tray at login
    assert "Icon=moltrex\n" in text
    autostart.disable()
    assert not entry().exists()
    assert not autostart.is_enabled()
    autostart.disable()  # already off: fine


def test_a_path_with_spaces_and_odd_characters_survives_the_round_trip(
    isolated_home: Path,
) -> None:
    command = [
        "/home/me/Vibe Coded Apps/moltrex/.venv/bin/python",
        "-m",
        "moltrex",
        'say "hi"',
        "100%",
        "C:\\path",
        "$HOME`x`",
        "",
    ]
    autostart.enable(command)
    assert exec_args(entry()) == [*command, "--background"]
    line = next(x for x in entry().read_text(encoding="utf-8").splitlines() if "Exec=" in x)
    assert '"/home/me/Vibe Coded Apps/moltrex/.venv/bin/python"' in line  # quoted, not split
    assert "100%%" in line
    assert '"C:\\\\\\\\path"' in line  # \ -> \\ inside the quotes, then doubled by the file


def test_a_line_break_cant_hide_a_second_key(isolated_home: Path) -> None:
    with pytest.raises(ValueError, match="line break"):
        autostart.enable(["/bin/moltrex\nHidden=true"])
    assert not entry().exists()


def test_writing_again_replaces_the_entry_and_leaves_no_temp_files(isolated_home: Path) -> None:
    autostart.enable(["/old/moltrex"])
    autostart.enable(["/new/moltrex"])
    assert exec_args(entry()) == ["/new/moltrex", "--background"]
    assert [p.name for p in entry().parent.iterdir()] == ["moltrex.desktop"]


def test_a_failed_write_leaves_the_old_entry_and_no_temp_file(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    autostart.enable(["/old/moltrex"])

    def refuse(self: Path, target: object) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        autostart.enable(["/new/moltrex"])
    assert exec_args(entry()) == ["/old/moltrex", "--background"]
    assert [p.name for p in entry().parent.iterdir()] == ["moltrex.desktop"]


@pytest.mark.parametrize(
    ("extra", "enabled"),
    [
        ("Hidden=true", False),  # how KDE's Autostart page switches it off
        ("Hidden=True", False),
        ("X-GNOME-Autostart-enabled=false", False),  # how GNOME's tools do
        ("X-GNOME-Autostart-enabled=False", False),
        ("Hidden=false", True),
        ("X-GNOME-Autostart-enabled=true", True),
        ("[Desktop Action other]\nHidden=true", True),  # another group doesn't count
        ("# Hidden=true", True),
    ],
)
def test_the_desktop_can_switch_it_off_without_deleting_it(
    isolated_home: Path, extra: str, enabled: bool
) -> None:
    entry().parent.mkdir(parents=True, exist_ok=True)
    entry().write_text(
        f"[Desktop Entry]\nType=Application\nExec=moltrex\n{extra}\n", encoding="utf-8"
    )
    assert autostart.is_enabled() is enabled


def test_an_unreadable_entry_counts_as_off(isolated_home: Path) -> None:
    entry().parent.mkdir(parents=True, exist_ok=True)
    entry().write_bytes(b"\xff\xfe not utf-8")
    assert not autostart.is_enabled()
    entry().unlink()
    entry().mkdir()  # a folder where the file should be
    assert not autostart.is_enabled()


def test_a_relative_config_home_is_ignored_as_the_spec_says(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    assert autostart.entry_path() == Path.home() / ".config" / "autostart" / "moltrex.desktop"
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    assert autostart.entry_path() == Path.home() / ".config" / "autostart" / "moltrex.desktop"


def test_it_starts_this_same_moltrex_again() -> None:
    assert autostart.launch_command() == [sys.executable, "-m", "moltrex"]
    assert autostart.supported() is sys.platform.startswith("linux")
