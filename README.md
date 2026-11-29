# Moltrex

A friendly download manager for Linux, with Windows coming later. Click a download in your
browser and Moltrex asks *"Download with Moltrex?"*. After that it downloads faster, resumes
after crashes, sorts files into tidy folders, and automatically checks published checksums
(🟢 Verified / ⚪ No checksum / 🔴 Mismatch).

> **Status:** early development (Phase 2: the desktop app). No packages yet; run it from
> source as below. See [ROADMAP.md](ROADMAP.md).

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

Run it from source:

```bash
uv run moltrex                                    # open the window
uv run python scripts/install_dev_launcher.py     # add "Moltrex (dev)" to your app menu
uv run python scripts/install_dev_launcher.py --remove   # take it out again
```

The menu entry starts this checkout's `.venv`, so keep the folder where it is (or run the
script again after moving it).

- Plan and current status: [ROADMAP.md](ROADMAP.md)
- Why things are the way they are: [DECISIONS.md](DECISIONS.md)

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
