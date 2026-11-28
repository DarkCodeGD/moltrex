# Spikes

Throwaway experiments that settle a risky question **before** real code depends on the answer.
Each spike folder records its result in a README and in a `DECISIONS.md` entry. Spike code is
excluded from lint/type checks and is never imported by `src/`.

| Spike | Question | Result | Decision |
| --- | --- | --- | --- |
| [native-messaging](native-messaging/) | Can each browser reach a running app through native messaging? | ✅ Firefox 161 and Brave 1.100 (.rpm), full round trip | D18 |
| torrent (results only, below) | Does libtorrent install and resolve a magnet on our Python? | ✅ on Python 3.13; ❌ no wheel for 3.14 | D17 |

## Torrent spike (2026-11-28, Fedora 44)

- `pip install libtorrent` gives 2.1.3, but PyPI wheels exist only for cp39–cp313. Python 3.14 (Fedora 44's
  system Python) has no wheel, so Moltrex pins 3.13 and ships its own interpreter.
- Python 3.13 + libtorrent 2.1.3 resolved the metadata of the Big Buck Bunny test torrent (Creative
  Commons) from a magnet link in 3 s with 5 peers. It ran in `upload_mode`, so no file data was
  downloaded or seeded.
