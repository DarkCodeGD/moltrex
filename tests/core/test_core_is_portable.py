# SPDX-License-Identifier: GPL-3.0-or-later
"""The core imports on any OS. Runs on the Windows CI job too (golden rule 8, D15)."""

from __future__ import annotations

import importlib
import pkgutil

import moltrex.core


def test_every_core_module_imports() -> None:
    for mod in pkgutil.walk_packages(moltrex.core.__path__, prefix="moltrex.core."):
        importlib.import_module(mod.name)
