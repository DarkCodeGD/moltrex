# SPDX-License-Identifier: GPL-3.0-or-later
"""File names from strangers become names that are safe on every disk (D29)."""

from __future__ import annotations

import random

import pytest

from moltrex.core.filenames import MAX_BYTES, numbered, sanitise, split_ext


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("report.pdf", ("report", ".pdf")),
        ("linux-6.1.tar.xz", ("linux-6.1", ".tar.xz")),
        ("Backup.TAR.GZ", ("Backup", ".TAR.GZ")),
        ("v1.2.3-linux.zip", ("v1.2.3-linux", ".zip")),
        ("README", ("README", "")),
        ("Notes v2.final draft", ("Notes v2.final draft", "")),  # a space: not an extension
        (".bashrc", (".bashrc", "")),
        ("trailing.", ("trailing.", "")),
        ("model.safetensors", ("model", ".safetensors")),
        (".tar.gz", (".tar", ".gz")),  # nothing in front: not the double extension
    ],
)
def test_extensions(name: str, parts: tuple[str, str]) -> None:
    assert split_ext(name) == parts


def test_collisions_number_the_stem_not_the_extension() -> None:
    assert numbered("report.pdf", 1) == "report (1).pdf"
    assert numbered("linux-6.1.tar.xz", 2) == "linux-6.1 (2).tar.xz"
    assert numbered("README", 3) == "README (3)"


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("report.pdf", "report.pdf"),
        ("../../.bashrc", "_.._.bashrc"),  # no way out of the folder
        ("..", "download"),
        ("", "download"),
        ("   ", "download"),
        (".hidden", "hidden"),  # nothing sneaks in as a hidden file
        ("name. . .", "name"),  # Windows would drop these anyway
        ('a<b>c:d"e|f?g*h.txt', "a_b_c_d_e_f_g_h.txt"),  # illegal on FAT/exFAT/NTFS
        ("C:\\Users\\x\\file.txt", "C__Users_x_file.txt"),
        ("tab\there\nnew\rline.txt", "tab here new line.txt"),
        ("wide\u2003\u2003space.txt", "wide space.txt"),
        ("bell\x07.txt", "bell_.txt"),
        ("invoice\u202efdp.exe", "invoicefdp.exe"),  # the right-to-left override trick
        ("zero\u200bwidth.txt", "zerowidth.txt"),
        ("CON", "_CON"),
        ("con.txt", "_con.txt"),
        ("LPT1.tar.gz", "_LPT1.tar.gz"),
        ("CONSOLE.txt", "CONSOLE.txt"),  # only the exact reserved names
        ("e\u0301te\u0301.txt", "\u00e9t\u00e9.txt"),  # NFC: one form of é, not two
        ("résumé 日本語.pdf", "résumé 日本語.pdf"),
        ("bad\udcff.txt", "bad_.txt"),  # a lone surrogate from a non-UTF-8 header
    ],
)
def test_sanitise(raw: str, clean: str) -> None:
    assert sanitise(raw) == clean


def test_long_names_are_cut_in_bytes_keeping_the_extension() -> None:
    name = "日" * 200 + ".tar.gz"  # 600 bytes of UTF-8 in the stem
    clean = sanitise(name)
    assert clean.endswith(".tar.gz") and len(clean.encode()) <= MAX_BYTES
    assert clean.startswith("日" * 77)  # cut on a character boundary, never mid-character


def test_the_fallback_can_be_chosen() -> None:
    assert sanitise("///", fallback="video") == "___"
    assert sanitise(" . ", fallback="video") == "video"


ALPHABET = (
    "abcXYZ019 ._-()[]"  # ordinary
    '<>:"/\\|?*\x00\x01\x1f\x7f\t\n'  # forbidden and control
    "\u202e\u200b\ufeff\u2003\u00a0"  # invisible and odd spaces
    "éü日本\u0301\U0001f600"  # multi-byte, a combining accent, an emoji
    "\udcff"  # a lone surrogate
)


def test_fuzz_sanitised_names_are_always_safe_and_stable() -> None:
    rng = random.Random(29)  # seeded: a failure is reproducible
    for _ in range(3000):
        raw = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 120)))
        if rng.random() < 0.2:
            raw = raw * 10  # long enough to need cutting
        clean = sanitise(raw)
        assert clean, raw
        assert sanitise(clean) == clean, repr(raw)  # a resumed job lands on the same name
        assert len(clean.encode("utf-8")) <= MAX_BYTES, repr(raw)
        assert not set(clean) & set('<>:"/\\|?*\u202e\u200b\ufeff'), repr(raw)
        assert all(ord(ch) >= 32 and ord(ch) != 127 for ch in clean), repr(raw)
        assert not clean.startswith((".", " ")) and not clean.endswith((".", " ")), repr(raw)
        assert clean.split(".", 1)[0].upper() not in {"CON", "PRN", "AUX", "NUL"}, repr(raw)
