# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared pytest setup.

Tests that need Linux-only APIs are marked `@pytest.mark.linux` and skipped elsewhere, so the
Windows CI job can run the rest of the suite and catch Linux-only code creeping into the core
long before the Windows release (D15).
"""

from __future__ import annotations

import sys

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    del config
    if sys.platform.startswith("linux"):
        return
    skip = pytest.mark.skip(reason="Linux-only test")
    for item in items:
        if "linux" in item.keywords:
            item.add_marker(skip)
