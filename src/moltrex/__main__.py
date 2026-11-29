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
    parser.add_argument(
        "--debug", action="store_true", help="verbose logging (same as MOLTREX_DEBUG=1)"
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="start in the tray without opening the window (how a login start runs)",
    )
    parser.add_argument(
        "urls", nargs="*", metavar="URL",
        help="links to download; if Moltrex is already running, they're added there",
    )  # fmt: skip
    args = parser.parse_args(argv)

    from moltrex.app import run  # imported late so `--version` stays instant

    return run(debug=args.debug, urls=args.urls, background=args.background)


if __name__ == "__main__":
    sys.exit(main())
