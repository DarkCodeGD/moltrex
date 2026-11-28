# SPDX-License-Identifier: GPL-3.0-or-later
"""Start the real `python -m moltrex` in the test's fake home, wait for its window, close it.

The window is drawn offscreen (the env from conftest.py), so the process runs until asked to
stop, like the real app. `stop()` sends SIGTERM, which is what logging out of the desktop sends.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from dataclasses import dataclass

from moltrex.logsetup import LOG_FILE_NAME
from moltrex.platform import paths

READY = "Window shows"  # logged once the window has loaded the queue
TIMEOUT = 30.0


@dataclass
class Stopped:
    returncode: int
    stderr: str
    log: str


def start(*args: str) -> subprocess.Popen[str]:
    proc = subprocess.Popen(  # noqa: S603 - our own program, fixed arguments
        [sys.executable, "-m", "moltrex", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    log_file = paths.log_dir() / LOG_FILE_NAME  # the same fake home the process inherited
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if log_file.exists() and READY in log_file.read_text(encoding="utf-8"):
            return proc
        if proc.poll() is not None:
            _, err = proc.communicate()
            raise AssertionError(f"Moltrex exited early ({proc.returncode}): {err}")
        time.sleep(0.05)
    proc.kill()
    raise AssertionError(f"Moltrex's window wasn't up within {TIMEOUT:.0f} s")


def stop(proc: subprocess.Popen[str]) -> Stopped:
    proc.send_signal(signal.SIGTERM)
    try:
        _, err = proc.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    log = (paths.log_dir() / LOG_FILE_NAME).read_text(encoding="utf-8")
    return Stopped(proc.returncode, err, log)
