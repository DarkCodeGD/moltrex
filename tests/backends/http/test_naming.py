# SPDX-License-Identifier: GPL-3.0-or-later
"""Naming a download (Content-Disposition, URL, MIME) and moving it into place (D29)."""

from __future__ import annotations

import errno
import os
import threading
from pathlib import Path

import pytest
from yarl import URL

from moltrex.backends.http import naming
from moltrex.backends.http.naming import disposition_filename, place, resolve
from moltrex.core.organise import OrganiseRules


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ('attachment; filename="report.pdf"', "report.pdf"),
        ("attachment; filename=report.pdf", "report.pdf"),
        ("attachment; filename=my report.pdf", "my report.pdf"),  # unquoted, with a space
        ('attachment; filename="a;b.txt"', "a;b.txt"),  # ; inside quotes
        ('attachment; filename="say \\"hi\\".txt"', 'say "hi".txt'),  # escaped quotes
        ("attachment; FILENAME=Upper.txt", "Upper.txt"),
        # RFC 5987 beats the plain name, whichever comes first (RFC 6266)
        (
            "attachment; filename=\"fallback.pdf\"; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf",
            "résumé.pdf",
        ),
        (
            "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf; filename=\"fallback.pdf\"",
            "résumé.pdf",
        ),
        ("attachment; filename*=iso-8859-1'en'%A3%20rates.txt", "£ rates.txt"),
        ("attachment; filename*=\"UTF-8''quoted%20star.txt\"", "quoted star.txt"),
        # an unreadable filename* falls back to filename
        ("attachment; filename*=UTF-8''%FF%FE.txt; filename=\"ok.txt\"", "ok.txt"),
        ("attachment; filename*=no-such-charset''x.txt; filename=\"ok.txt\"", "ok.txt"),
        ('attachment; filename*=garbage; filename="ok.txt"', "ok.txt"),
        # how real servers break the rules
        ('attachment; filename="na%C3%AFve.txt"', "naïve.txt"),  # %-encoded UTF-8
        ('attachment; filename="100%.txt"', "100%.txt"),  # a real percent sign stays
        ('attachment; filename="=?UTF-8?B?w6l0w6kudHh0?="', "été.txt"),  # RFC 2047
        ('attachment; filename="résumé.pdf"', "résumé.pdf"),  # raw UTF-8
        # no name at all
        ("attachment", None),
        ("inline", None),
        ('attachment; name="field"', None),
        ("attachment; filename=", None),
        ('attachment; ; junk; filename="after-junk.txt"', "after-junk.txt"),
    ],
)
def test_content_disposition(header: str, name: str | None) -> None:
    assert disposition_filename(header) == name


URL_ = URL("https://cdn.example/releases/v1.2/moltrex-1.2.3.tar.gz?sig=abc")


def test_the_users_choice_wins_but_is_still_sanitised() -> None:
    assert resolve("../mine.zip", 'attachment; filename="server.zip"', URL_, None) == "_mine.zip"


def test_content_disposition_beats_the_url() -> None:
    assert resolve(None, 'attachment; filename="server.zip"', URL_, None) == "server.zip"


def test_the_url_names_the_file_without_a_header() -> None:
    assert resolve(None, None, URL_, "application/gzip") == "moltrex-1.2.3.tar.gz"
    assert resolve(None, None, URL("https://x.test/a%20b%2Fc.txt"), None) == "a b_c.txt"


def test_a_header_name_is_sanitised_like_any_other() -> None:
    assert resolve(None, 'attachment; filename="../../.bashrc"', URL_, None) == "_.._.bashrc"


@pytest.mark.parametrize(
    ("url", "content_type", "name"),
    [
        ("https://x.test/", "application/pdf", "download.pdf"),
        ("https://x.test/get?id=5", "application/zip", "get.zip"),
        ("https://x.test/get", "text/html; charset=utf-8", "get.html"),
        ("https://x.test/get", "application/octet-stream", "get"),  # bytes: no guess
        ("https://x.test/get", "application/x-made-up", "get"),
        ("https://x.test/get", None, "get"),
        ("https://x.test/song.mp3", "application/pdf", "song.mp3"),  # a name's own extension stays
    ],
)
def test_the_content_type_adds_a_missing_extension(
    url: str, content_type: str | None, name: str
) -> None:
    assert resolve(None, None, URL(url), content_type) == name


# --- place: the final move ---------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "Downloads"
    path.mkdir()
    return path


def part_in(folder: Path, data: bytes = b"new") -> Path:
    part = folder / "x.job12345.part"
    part.write_bytes(data)
    return part


def test_place_uses_the_name_when_it_is_free(folder: Path) -> None:
    final = place(part_in(folder), "report.pdf")
    assert final == folder / "report.pdf" and final.read_bytes() == b"new"
    assert sorted(p.name for p in folder.iterdir()) == ["report.pdf"]  # no .part left behind


def test_place_never_replaces_a_file(folder: Path) -> None:
    (folder / "linux-6.1.tar.xz").write_bytes(b"mine")
    (folder / "linux-6.1 (1).tar.xz").write_bytes(b"mine too")
    final = place(part_in(folder), "linux-6.1.tar.xz")
    assert final.name == "linux-6.1 (2).tar.xz" and final.read_bytes() == b"new"
    assert (folder / "linux-6.1.tar.xz").read_bytes() == b"mine"


def test_place_never_replaces_a_folder_or_a_dangling_link(folder: Path) -> None:
    (folder / "a.bin").mkdir()
    if os.name != "nt":
        (folder / "a (1).bin").symlink_to(folder / "nowhere")
    final = place(part_in(folder), "a.bin")
    assert final.name == ("a (2).bin" if os.name != "nt" else "a (1).bin")


def test_two_downloads_finishing_with_one_name_both_survive(folder: Path) -> None:
    """Check-then-rename would let one silently replace the other."""
    parts = []
    for i in range(16):
        part = folder / f"x.{i:08d}.part"
        part.write_bytes(str(i).encode())
        parts.append(part)
    barrier, finals = threading.Barrier(len(parts)), []

    def finish(part: Path) -> None:
        barrier.wait()
        finals.append(place(part, "same.iso"))

    threads = [threading.Thread(target=finish, args=(p,)) for p in parts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(finals)) == 16
    assert sorted(f.read_bytes() for f in finals) == sorted(str(i).encode() for i in range(16))


def test_without_hard_links_it_still_never_replaces(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAT32/exFAT sticks and some network shares have no hard links."""

    def no_links(src: object, dst: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(naming.os, "link", no_links)
    (folder / "song.mp3").write_bytes(b"mine")
    final = place(part_in(folder), "song.mp3")
    assert final.name == "song (1).mp3" and final.read_bytes() == b"new"
    assert (folder / "song.mp3").read_bytes() == b"mine"
    assert not list(folder.glob("*.part"))


def test_a_folder_it_may_not_write_to_raises(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(src: object, dst: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(naming.os, "link", denied)
    monkeypatch.setattr(naming.os, "rename", denied)
    with pytest.raises(PermissionError):
        place(part_in(folder), "x.bin")


# --- place: sorting into per-type folders (D30) ------------------------------------------------

RULES = OrganiseRules.from_lists({"disk_images": "iso", "videos": "mp4"})


def test_place_sorts_into_the_type_folder_making_it_if_needed(folder: Path) -> None:
    final = place(part_in(folder), "Fedora.iso", RULES)
    assert final == folder / "Disk images" / "Fedora.iso" and final.read_bytes() == b"new"
    assert not list(folder.glob("*.part"))


def test_collisions_are_checked_in_the_type_folder(folder: Path) -> None:
    (folder / "Disk images").mkdir()
    (folder / "Disk images" / "Fedora.iso").write_bytes(b"mine")
    (folder / "Fedora (1).iso").write_bytes(b"unrelated")  # the top folder doesn't matter
    final = place(part_in(folder), "Fedora.iso", RULES)
    assert final == folder / "Disk images" / "Fedora (1).iso"
    assert (folder / "Disk images" / "Fedora.iso").read_bytes() == b"mine"


def test_unlisted_types_go_to_other(folder: Path) -> None:
    assert place(part_in(folder), "notes.txt", RULES) == folder / "Other" / "notes.txt"


def test_a_file_where_the_type_folder_should_be_keeps_it_unsorted(folder: Path) -> None:
    (folder / "Videos").write_bytes(b"someone's file called Videos")
    final = place(part_in(folder), "clip.mp4", RULES)
    assert final == folder / "clip.mp4"  # finished and safe, just not sorted
    assert (folder / "Videos").read_bytes() == b"someone's file called Videos"


@pytest.mark.linux
def test_a_type_folder_it_may_not_write_to_keeps_it_unsorted(folder: Path) -> None:
    (folder / "Videos").mkdir(mode=0o500)
    try:
        final = place(part_in(folder), "clip.mp4", RULES)
    finally:
        (folder / "Videos").chmod(0o700)
    assert final == folder / "clip.mp4"


def test_a_type_folder_on_another_drive_keeps_it_unsorted(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E.g. ~/Downloads/Videos is a symlink to a second disk: no link or rename can cross it.
    (Copying a big file at 100% is a later improvement; D30.)"""
    real_link, real_rename = os.link, os.rename

    def cross_device(src: object, dst: object) -> None:
        if "Videos" in str(dst):
            raise OSError(errno.EXDEV, "Invalid cross-device link")

    def link(src: str, dst: str) -> None:
        cross_device(src, dst)
        real_link(src, dst)

    def rename(src: str, dst: str) -> None:
        cross_device(src, dst)
        real_rename(src, dst)

    monkeypatch.setattr(naming.os, "link", link)
    monkeypatch.setattr(naming.os, "rename", rename)
    assert place(part_in(folder), "clip.mp4", RULES) == folder / "clip.mp4"


def test_place_is_all_or_nothing_when_the_part_name_cant_be_dropped(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses to delete an open file. Then the move is undone: the file keeps exactly
    one name (the .part, so a retry finds it), never two."""
    part = part_in(folder)
    real_unlink = Path.unlink

    def busy(self: Path, missing_ok: bool = False) -> None:
        if self.suffix == ".part":
            raise PermissionError(32, "The process cannot access the file")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", busy)
    with pytest.raises(PermissionError):
        place(part, "report.pdf")
    assert sorted(p.name for p in folder.iterdir()) == [part.name]
    assert part.read_bytes() == b"new"
