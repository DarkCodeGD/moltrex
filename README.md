# Moltrex

A friendly download manager for Linux, with Windows coming later. Click a download in your
browser and Moltrex asks *"Download with Moltrex?"*. After that it downloads faster, resumes
after crashes, sorts files into tidy folders, and automatically checks published checksums
(🟢 Verified / ⚪ No checksum / 🔴 Mismatch).

> **Status:** early development (Phase 0). Nothing to install yet. See [ROADMAP.md](ROADMAP.md).

## Development

Requires [uv](https://docs.astral.sh/uv/). uv fetches Python 3.13 automatically.

```bash
uv sync                      # create .venv with dev tools
uv run ruff check            # lint
uv run ruff format --check   # formatting
uv run pyright               # types
uv run lint-imports          # architecture rules (golden rules 1, 2, 8)
uv run pytest                # tests
```

- Plan and current status: [ROADMAP.md](ROADMAP.md)
- Why things are the way they are: [DECISIONS.md](DECISIONS.md)

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
