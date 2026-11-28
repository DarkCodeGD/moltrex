# SPDX-License-Identifier: GPL-3.0-or-later
"""Logging: private rotating files, secrets scrubbed everywhere, debug toggle works."""

from __future__ import annotations

import logging
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from moltrex.logsetup import LOG_FILE_NAME, configure_logging, debug_requested
from moltrex.platform import paths

SECRET = "s3cr3tVALUE123"
log = logging.getLogger("moltrex.test")


def _flush() -> None:
    for handler in logging.getLogger().handlers:
        handler.flush()


def test_writes_to_log_file(tmp_path: Path) -> None:
    log_file = configure_logging(tmp_path / "logs", console=False)
    log.info("hello %s", "world")
    _flush()
    assert log_file == tmp_path / "logs" / LOG_FILE_NAME
    assert "moltrex.test: hello world" in log_file.read_text(encoding="utf-8")


def test_secrets_in_args_and_tracebacks_are_scrubbed(tmp_path: Path) -> None:
    log_file = configure_logging(tmp_path, console=False)
    log.warning("headers=%s", {"Cookie": f"sid={SECRET}"})
    try:
        raise RuntimeError(f"403 for url='https://x.io/f.iso?X-Amz-Signature={SECRET}'")
    except RuntimeError:
        log.exception("download failed")
    _flush()
    text = log_file.read_text(encoding="utf-8")
    assert "download failed" in text and "RuntimeError" in text
    assert SECRET not in text


def test_console_output_is_scrubbed_too(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(tmp_path, console=True)
    log.error("Authorization: Bearer %s", SECRET)
    err = capsys.readouterr().err
    assert "Authorization" in err
    assert SECRET not in err


def test_debug_toggle_controls_levels(tmp_path: Path) -> None:
    log_file = configure_logging(tmp_path, console=False, debug=False)
    log.debug("quiet-line")
    configure_logging(tmp_path, console=False, debug=True)  # reconfigure in place
    log.debug("loud-line")
    _flush()
    text = log_file.read_text(encoding="utf-8")
    assert "quiet-line" not in text
    assert "loud-line" in text
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_moltrex_handler", False)]
    assert len(ours) == 1  # reconfiguring replaced our handler instead of stacking a second one


@pytest.mark.parametrize(
    ("value", "expected"), [("1", True), ("yes", True), ("0", False), ("", False)]
)
def test_debug_env_var(monkeypatch: pytest.MonkeyPatch, value: str, expected: bool) -> None:
    monkeypatch.setenv("MOLTREX_DEBUG", value)
    assert debug_requested() is expected


@pytest.mark.linux
def test_log_files_are_private_including_rotated_ones(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_file = configure_logging(log_dir, console=False, max_bytes=200, backup_count=2)
    for i in range(30):
        log.info("line %03d %s", i, "x" * 40)  # enough to rotate a few times
    _flush()
    files = sorted(log_dir.iterdir())
    assert len(files) == 3  # moltrex.log + 2 backups: rotation is bounded
    assert stat.S_IMODE(log_dir.stat().st_mode) == 0o700
    for f in files:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f.name
    assert log_file in files


@pytest.mark.linux
def test_log_dir_follows_xdg_state_home(isolated_home: Path) -> None:
    assert paths.log_dir() == isolated_home / ".local/state/moltrex/log"
    assert paths.config_dir() == isolated_home / ".config/moltrex"


def test_starting_the_app_writes_a_log_into_the_isolated_home() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "moltrex", "--debug"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    log_file = paths.log_dir() / LOG_FILE_NAME  # same fake env the subprocess inherited
    assert "Moltrex 0.0.1 starting" in log_file.read_text(encoding="utf-8")


def test_first_run_writes_a_commented_settings_file() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "moltrex"], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    settings_file = paths.config_dir() / "settings.toml"
    assert settings_file.read_text(encoding="utf-8").startswith("# Moltrex settings.")
