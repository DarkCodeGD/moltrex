# Moltrex

A Linux-first download manager for everyday users (PySide6 app + Firefox/Chromium extension).
The plan lives in [ROADMAP.md](ROADMAP.md); the reasons behind it live in [DECISIONS.md](DECISIONS.md).
(The same lines work in an `AGENTS.md` for other coding agents.)

## Start of every session

1. Read [ROADMAP.md](ROADMAP.md) → "Current status" and the active phase.
2. Skim [DECISIONS.md](DECISIONS.md) before proposing architecture changes. Don't re-argue a
   decision without new information; if one changes, add a new entry and mark the old one
   Superseded.
3. If the project has had no commit for longer than its refresh threshold (Refresh after: 60
   days), offer a refresh check first (the `project-refresh` skill: a report of outdated
   runtimes, dependencies and APIs, read from current docs; it changes nothing until approved).
4. If the active phase is complete, stop: run the phase-gate review (the `project-roadmap`
   skill, or by hand: check the plan against the code, the category's must-haves, what the next
   phase needs first and the debt just added), suggest additions, and wait for approval before
   starting the next phase.
5. Otherwise continue with the first unchecked item unless the user asks for something else.

## End of every work session

- Tick finished items (concise one-liners with decision refs) and update "Current status":
  active phase, date, next item, the check command's result.
- Record new architectural decisions in DECISIONS.md with their **why**.
- Run `./scripts/check.sh` before declaring work done. It runs ruff (lint + format), pyright,
  import-linter and pytest, plus `npm test` in `extension/` once that exists. CI runs the same script.
