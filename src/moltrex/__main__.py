# SPDX-License-Identifier: GPL-3.0-or-later
"""Command-line entry point: `moltrex` or `python -m moltrex`."""

from __future__ import annotations

import argparse
import sys

from moltrex import __version__


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and hand off to the composition root."""
    parser = argparse.ArgumentParser(prog="moltrex", description="A friendly download manager.")
    parser.add_argument("--version", action="version", version=f"Moltrex {__version__}")
    args, rest = parser.parse_known_args(argv)
    del args

    from moltrex.app import run  # imported late so `--version` stays instant

    return run(rest)


if __name__ == "__main__":
    sys.exit(main())
