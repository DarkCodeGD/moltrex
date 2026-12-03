# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared pytest setup.

* **Isolation:** every test gets a throwaway HOME and XDG/AppData dirs, so no test can ever
  read or write the developer's real `~/.config/moltrex`, queue, logs or Downloads folder.
  Subprocesses started by a test inherit the same fake environment. On Windows, platformdirs
  asks the Windows API for known folders and ignores %APPDATA%, so the WIN_PD_OVERRIDE_*
  variables (platformdirs' official hook) are set as well. `test_isolation.py` proves it on
  every OS.
* **Logging hygiene:** handlers installed by `configure_logging()` are removed after each test.
* **Linux-only tests** are marked `@pytest.mark.linux` and skipped elsewhere, so the Windows CI
  job can run the rest of the suite and catch Linux-only code creeping into the core (D15).
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fakes import FakeClock

# Qt draws into memory in tests and on CI: no display server, no window popping up on the desktop.
# Set before any test imports Qt; a value from the environment wins (a developer watching).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "no_proxy")

_ENV_DIRS = {
    "HOME": "home",
    "XDG_CONFIG_HOME": "home/.config",
    "XDG_STATE_HOME": "home/.local/state",
    "XDG_DATA_HOME": "home/.local/share",
    "XDG_CACHE_HOME": "home/.cache",
    "XDG_DOWNLOAD_DIR": "home/Downloads",
    "APPDATA": "home/AppData/Roaming",  # Windows equivalents
    "LOCALAPPDATA": "home/AppData/Local",
    "USERPROFILE": "home",
    # platformdirs on Windows: these beat the Windows API lookups (platformdirs >= 4.4)
    "WIN_PD_OVERRIDE_APPDATA": "home/AppData/Roaming",
    "WIN_PD_OVERRIDE_LOCAL_APPDATA": "home/AppData/Local",
    "WIN_PD_OVERRIDE_DOWNLOADS": "home/Downloads",
    "WIN_PD_OVERRIDE_PERSONAL": "home/Documents",
}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_runtime: Path) -> Path:
    """Point HOME and every per-user data dir at a fresh temp folder for this test."""
    for var, rel in _ENV_DIRS.items():
        path = tmp_path / rel
        path.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(var, str(path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(isolated_runtime))
    monkeypatch.delenv("MOLTREX_DEBUG", raising=False)
    # "Same as the desktop" is the default proxy setting (D49): a developer's own proxy must
    # not reroute the tests' local servers.
    for var in _PROXY_VARS:
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.upper(), raising=False)
    return tmp_path / "home"


@pytest.fixture
def isolated_runtime() -> Iterator[Path]:
    """A fresh XDG_RUNTIME_DIR (the app's socket and instance lock), never the real
    /run/user/<uid>. Short and under the system temp dir, because a Unix socket path must fit
    in ~107 bytes and pytest's tmp_path with a long test name doesn't."""
    folder = Path(tempfile.mkdtemp(prefix="mx-"))
    folder.chmod(0o700)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(autouse=True)
def _reset_logging() -> Iterator[None]:
    """Undo whatever a test did to the root logger."""
    root = logging.getLogger()
    before_handlers, before_level = list(root.handlers), root.level
    yield
    for handler in [h for h in root.handlers if h not in before_handlers]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(before_level)
    logging.captureWarnings(False)


@pytest.fixture
def clock() -> FakeClock:
    """A clock that jumps forward instantly when slept on."""
    return FakeClock()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    del config
    if sys.platform.startswith("linux"):
        return
    skip = pytest.mark.skip(reason="Linux-only test")
    for item in items:
        if "linux" in item.keywords:
            item.add_marker(skip)
