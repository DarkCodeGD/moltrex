#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# The project's one check command. CI runs exactly this, so "green locally" means "green in CI".
set -euo pipefail
cd "$(dirname "$0")/.."

echo "▶ ruff (lint)";        uv run ruff check
echo "▶ ruff (format)";      uv run ruff format --check
echo "▶ pyright (types)";    uv run pyright
echo "▶ import-linter";      uv run lint-imports
echo "▶ pytest";             uv run pytest "$@"
if [[ -f extension/package.json ]]; then
  echo "▶ extension tests";  (cd extension && npm test)
fi
echo "✅ all checks passed"
