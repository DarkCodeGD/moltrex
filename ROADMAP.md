# Moltrex Roadmap

> **Source of truth for what to build next.** Claude: read "Current status" first, work on the
> first unchecked item in the active phase, tick boxes as items land, and update "Current status"
> before the session ends. Decisions and their reasons live in [DECISIONS.md](DECISIONS.md).
>
> **Phase gate:** when a phase's last item is ticked, stop. Before starting the next phase, run
> the phase-gate review (the `project-roadmap` skill): check the plan against the code, the
> category's must-haves, what the next phase needs first and the debt just added, then suggest
> additions and wait for approval.
>
> **Phases hold only what ships in 1.0.** Everything else waits in "After 1.0" at the bottom:
> don't start those items before 1.0 ships unless the user moves one up.
>
> **Refresh after:** 60 days

## Moltrex 1.0 (the shipping line)

1.0 ships when all of this is true:

- A non-technical Linux user can install Moltrex and its Firefox or Chrome-family extension, click
  a download link, answer "Download with Moltrex?", and get the file, including links that need
  a login (cookies, headers and referrer come from the browser).
- HTTP downloads use several connections, pause and resume, respect a limit on how many run at
  once, and survive an app crash, a reboot or a pulled network cable without losing finished bytes.
- Files land in tidy per-type folders with clean names, and every failure the user sees is a
  plain sentence with a suggested fix. HTTP codes appear only under "Details".
- Any download with a published checksum is verified automatically and labelled 🟢 Verified,
  ⚪ No checksum or 🔴 Mismatch. A mismatch offers one-click re-download.
- Video (yt-dlp), images (page scanner, gallery picker, gallery-dl) and torrents (libtorrent) run
  through the same queue and UI as HTTP files, and the user never has to know which backend runs.
- The first-party plugins ship: done notifications, safe auto-extract, video conversion presets,
  the GitHub downloader, save webpage and one-click install.
- The link detector labels candidate links on a page by confidence and never claims certainty.
- It works with Firefox and Chrome-family browsers installed as .deb/.rpm and as Snap (Ubuntu's
  default Firefox is a Snap), and has a documented, tested path for Flatpak browsers (see the
  Phase 0 spike).
- It installs on Fedora and Ubuntu/Debian from a .rpm, a .deb, or a one-command install script
  from GitHub Releases (D13). Moltrex itself ships no Snap or Flatpak. Both extensions are
  listed on AMO and the Chrome Web Store.

## Current status

- **Active phase:** Phase 4: Integrity checking, starting with the Phase 3 gate's follow-ups
- **Last updated:** 2026-12-18 (Phase 3 gate passed; the owner approved all its suggestions.
  Nothing of them is built yet. Don't run the gate again: `plan_status.py` says it's due only
  until Phase 4's first tick)
- **Next, first:** Round U, the "Follow-ups from the Phase 3 gate" at the top of Phase 4, with
  the form-download bug (it loses files) before anything else. Then Phase 4's two design items
- **The owner's to do:** nothing before Round U. Their Firefox has the signed add-on 0.1.0.134,
  which lacks the Alt+click fix (D77); it comes with the build signed at Round U's end, then they
  retest Alt+click. Also still untried by hand: "Get a new link" on a real site
- **Owner tested by hand (2026-12-18):** quitting (D75), a click with Moltrex closed (D76), the
  right-click switch and "Skip small files" all work in their Firefox
- **Done-when test:** Phase 3's, met (2026-12-17) in real browsers on Fedora 45 KDE, all .rpm:
  Firefox 162, Brave 1.101 and Chrome 158 each pass `scripts/e2e_catch.py` (a logged-in
  download), `scripts/e2e_restart.py` (it survives Moltrex ended or killed and the browser
  closed) and `scripts/e2e_new_link.py` (an expired link); the last two passed again in all three on
  2026-12-18, at the gate. Headless, so how it looks and feels
  is the owner's check. The fuzz test is `tests/ipc/test_fuzz.py` (D74). Phase 2's, all met (2026-12-03), on Fedora KDE Plasma (Wayland, NVIDIA)
  with `tests/perf_probe.py`: the smoke test adds, pauses, resumes and finishes a download
  through the window with the real HTTP engine (`tests/ui/test_smoke.py`); with 200 queued and
  10 downloading the longest frame is 9.5-11.9 ms (budget 50); a login start waiting in the tray
  uses 118 MB (budget 150; was 216 before D55). CI holds the same budgets offscreen
  (`tests/ui/test_performance.py`). Phase 1's: `tests/integration/test_http_engine.py`.
- **State:** `./scripts/check.sh` green locally (ruff, pyright, 4 import-linter contracts, 1888
  tests incl. 300 random segment schedules, real kill -9 runs, broken protocol messages, a
  pseudo-translated window and the window clicked and dragged onto offscreen, 60 s per-test
  timeout; the extension's 197 vitest tests plus Firefox's linter). CI runs the full check on
  Linux and the portable tests on Windows (public repo: github.com/DarkCodeGD/moltrex). The UI
  tests also pass 3/3 pinned to one CPU core shared with a CPU hog, the local stand-in for a
  slow CI runner.
- **Primary target:** Fedora KDE Plasma (Wayland), the owner's machine. Every "Done when" is
  verified there first; GNOME and Ubuntu come in Phase 10 (D16).
- **Done so far:**
  - Plan drafted, and D1 to D12 accepted by the owner (2026-11-28).
  - Distribution settled: .rpm / .deb / GitHub install script, no Snap or Flatpak for the app (D13).
  - Language confirmed: Python + PySide6, Rust considered and declined (D1). License: GPL-3.0 (D14).
  - Phase 0 (2026-11-28): repo skeleton + check script + CI workflow; architecture guard proven
    to catch violations; torrent spike forces Python 3.13 (D17); browser spike passes on Firefox
    and Brave, and found the Firefox/Chromium host paths (D18).
  - Phase 0 gate (2026-11-28): added CoreAPI, settings (D19), leak-free redirects and proxy support
    to Phase 1 in build order; CI actions bumped (Node 20 deprecation) and Dependabot added.
  - Phase 1 (2026-11-29): headless core + HTTP engine, D19 to D34; the Done-when test passes in
    full (1 GiB in 4.8 s incl. kill -9, >200 MB/s); 893 tests; CI 5/5 on Linux + Windows.
  - Phase 1 gate (2026-11-29): a proven bug (a pause during the final move re-downloads the file),
    the missing restart/change-folder actions, one shared local socket (D35), Retry-After,
    translatable error words and per-download speed limits added to Phase 2; "shut down when
    done" parked with the night scheduler.
  - Round G (2026-11-29): Phase 2's core follow-ups. Commit point for the final move (D36),
    restart/change-folder (D37), busy servers + Retry-After (D38), per-download speed limits
    (D39), one local socket + single instance (D35); 985 tests; CI 5/5.
  - Round H (2026-11-29): the first UI round. Qt Quick via PySide6 with our own components (D40),
    Obsidian & Ember / Ash themes and motion tokens (D41), the throttled event bridge, MoltenBar,
    the main window on the real core, Wayland-friendly single-instance focus (D35); 1193 tests;
    CI 5/5.
  - Round I (2026-11-29): the Add dialog with Save to a category or any folder (D42), drag &
    drop onto the window, category filters and search by website, the history with Clear
    history and files to the Trash only (D43); 1270 tests; CI 5/5.
  - Visual pass (2026-11-29): realistic screenshots in both themes at three widths; narrow
    inspector, toasts inside the list, wider names, words-stay-in-their-box tests.
  - Round J (2026-11-29): the tray with "keep downloading in the background" (D44), the
    clipboard pick-up in place of tray drops, start on login (D45), the Settings page (D46),
    the Volcano icon (D47, D48); 1364 tests; CI 5/5 on Linux + Windows at `8b9bc6f`, no
    annotations.
  - Owner's bug pass (2026-12-03): icons drew ~1 px low and right of their text (a Shape sizes
    itself to its drawing, not the 24 px grid); a disabled primary button was dark text on
    grey in an orange border. Both fixed with regression tests; 1375 tests.
  - Round K (2026-12-03): "Same as the desktop" follows KDE's proxy, then `*_proxy`, per address
    (D49); no automatic suspend while downloading (D50, jeepney); every error-card fix works,
    with "Try again" beside outside fixes (D51); the sign-in prompt with "Remember" in the
    keyring (D52); the first-run welcome card and per-view empty states (D53); a stray ✕ in
    narrow windows fixed; 1450 tests.
  - Phase 2 ✅ (2026-12-03), gate passed the same day.
  - Round L (2026-12-03): every string through `tr()`, the core's words marked without Qt and a
    pseudo-translation test of the real window (D54); the smoke test; a performance probe for
    frames and memory; the window built on first need, so the tray alone is 118 MB (D55);
    1486 tests.
  - Phase 2 gate and Round M (2026-12-03): cookies saved with their download (D56); queue
    order in the window, the window's size remembered, ARCHITECTURE.md caught up; the browser
    bridge's design pass: Moltrex asks in its own window (D57), Moltrex owns the rules (D58);
    1507 tests.
  - Round N (2026-12-03): the browser protocol v1 with its schema, kept in step with the parser
    by a test (D59); `moltrex-nmhost` and browser sessions on the app's socket; the
    native-messaging manifests written at every start (D60); a real Firefox and Brave reach the
    real host; 1665 tests.
  - Round O (2026-12-04): the extension's TypeScript workshop with its bridge client, dev
    loading in Firefox, Brave and Chrome, npm in CI (D61, D62); the rules in settings.toml and
    the app's side of every browser session (D63); "Download with Moltrex?" in its own window
    (D64); 1712 tests + 25 in the extension.
  - Round P (2026-12-04): a download's browser cookies saved with it, emptied by the database
    itself (D56); catching end to end, one rule order on both sides, `final_url` downloaded
    (D65); real Chrome and Firefox pass `scripts/e2e_catch.py`; 1768 tests + 87.
  - Round Q (2026-12-04): closing the question window lets the browser have the download and
    makes no rule (D64); dogfood builds, Firefox signed unlisted, `docs/DOGFOOD.md` (D66).
  - Round R (2026-12-04): the toolbar popup and options page (D67); Settings → Browser with a
    connection check that repairs (D68); "Download link with Moltrex" (D69); the bypass key's
    content script (D70); the extension says why when the browser keeps a download (D71). A
    manifest-write race found and fixed. `scripts/e2e_catch.py chrome` now also clicks the menu,
    Alt-clicks a link and checks the notice for real: 21 checks; 1788 tests + 158.
  - Round S (2026-12-04, from the owner's dogfooding): rule changes reach the browser at once,
    no restart, and the right-click switch follows them (D72); Firefox tells Moltrex a
    download's size, so "Skip small files" works there (D72). 1788 tests + 172.
  - Round T (2026-12-17): "Get a new link" for an expired one continues the same file, and a
    sign-in page never replaces a partly downloaded file (D73); a protocol fuzz test and the
    holes it found, file names cleaned at the core's door (D74); the browser matrix automated
    in real Firefox, Brave and Chrome, incl. a restart. 1877 tests + 196.
  - The owner's bug pass (2026-12-18): quitting really quits (D75), a click with Moltrex closed is
    asked about (D76), Alt+click works in Firefox (D77); `scripts/e2e_cold_start.py` and
    `e2e_bypass_key.py` drive a real Firefox. 1888 tests + 197.
  - Phase 3 ✅ and its gate (2026-12-18).

---

## The product in one paragraph

Moltrex is a free desktop download manager for ordinary Linux users, with Windows planned later.
It takes over downloads from the browser and makes them faster, resumable and organised. It
speaks plain language with sensible defaults and hides the knobs under "Advanced". Two things set
it apart from aria2 front-ends and JDownloader-style power tools: integrity checking is built in
(it finds and verifies published checksums for ISOs, LLM models and release files by itself), and
it helps users avoid fake download buttons. HTTP files, video, image galleries and torrents all
sit in one queue. It is FOSS under GPL-3.0-or-later (D14). It handles
users' browser cookies and runs installers, so security and honest wording matter more than they
would for a hobby tool.

## Golden rules (never break these)

1. **The core is backend-agnostic.** The queue, store, UI and plugins know only the `Downloader`
   interface and the `Job` model (D5). Each backend keeps its own data in an opaque
   `backend_state` blob. An `if backend == "torrent"` outside `moltrex/backends/` is a bug, and
   import-linter enforces this in CI.
2. **The UI talks to the core only through `CoreAPI`** (commands in, events out; D2). The Qt
   thread never does network or disk I/O and never touches the DB or a backend directly.
   Progress events are coalesced to about 5 updates per second per job, never one per chunk.
3. **Never lose a download.** A state change is persisted before it is announced. Data goes to
   `.part` files with an atomic rename at the end. Resume revalidates (ETag/Last-Modified/size)
   before reusing bytes, and when validation fails it restarts cleanly instead of stitching two
   versions of a file together.
4. **Secrets stay secret.** Cookies and auth headers are never logged, never put in error
   details or bug reports, are stored only with 0600 permissions, and are wiped when the job
   finishes.
5. **Untrusted input stays boxed.** Server-provided filenames are sanitised. Archives extract only
   inside their target folder (zip-slip, symlink and bomb limits). The native-messaging channel
   accepts only the documented message schema. Nothing runs or installs without an explicit user
   click.
6. **Plain language everywhere.** Every error that reaches the UI carries an `ErrorKind`, a human
   sentence and a suggested action (D12). Raw codes and stack traces appear only under "Details".
7. **Honest labels.** Integrity and link-detector results never overclaim. 🟢 means "matches the
   published checksum", not "safe". The detector says "looks like the real download", not "is".
8. **Platform code lives in `moltrex/platform/`.** Paths go through platformdirs, IPC goes through
   a transport abstraction, and desktop integration sits behind small interfaces, so Windows is a
   port and not a rewrite.

## Target architecture

```
moltrex/
├── src/moltrex/
│   ├── core/          Job model, state machine, queue + scheduler, CoreAPI, events, errors, naming/organise
│   ├── store/         SQLite (WAL) persistence + migrations
│   ├── backends/      Downloader implementations: http/, ytdlp/, gallerydl/, torrent/
│   ├── integrity/     checksum discovery (sidecars, SUMS files, GitHub, Hugging Face) + hashing
│   ├── linkscan/      link-detector scoring (pure functions, fed by the extension)
│   ├── plugins/       first-party plugins + the hook API: notify, extract, convert, github, webpage, install
│   ├── ipc/           protocol schema, local socket server, native-messaging host entry point
│   ├── platform/      Linux specifics today (paths, notifications, sleep inhibit, installers), Windows later
│   └── ui/            PySide6 app: main window, dialogs, tray, settings
├── extension/         one TypeScript codebase → Firefox + Chromium builds (MV3)
├── packaging/         native-messaging manifests, desktop file, distro packages
├── docs/              ARCHITECTURE.md, PROTOCOL.md, PLUGINS.md, user guide
└── tests/             unit, integration (local test HTTP server with fault injection), pytest-qt
```

Data flow: browser click → extension → native-messaging host stub → local socket → `CoreAPI.add`
→ store → scheduler → `Downloader` backend → events → store + UI + plugin hooks → integrity check
→ organise/rename → "done" plugins (notify, extract, …).

## Stack

License: GPL-3.0-or-later (D14); every dependency below is compatible with it.
Python 3.13, pinned and bundled with the app (D17: libtorrent has no 3.14 wheel yet), PySide6 6.11+ (LGPL), asyncio with aiohttp
for HTTP (D4), SQLite through the stdlib, platformdirs. yt-dlp (Unlicense), gallery-dl (GPL-2.0)
and ffmpeg run as subprocesses (D8). libtorrent runs through its Python bindings (BSD). The
extension uses TypeScript, esbuild and webextension-polyfill. Tooling: uv, ruff, pyright, pytest,
pytest-qt, pytest-asyncio, import-linter, and vitest for the extension.

---

## Phase 0 — Setup and risk spikes ✅ (2026-11-28)

The two biggest unknowns are whether sandboxed browsers can reach the app and whether libtorrent
installs cleanly. Both could change the architecture, so they are tested before any real code.

- [x] License chosen: GPL-3.0-or-later (D14, 2026-11-28)
- [x] Repo initialised: git on `main`, GPL-3.0 `LICENSE`, uv + ruff + pyright + pytest, src layout
      with one package per layer, `moltrex` CLI entry, SPDX-header test, `scripts/check.sh` (2026-11-28)
- [x] CI runs the check command on every push, so the green bar exists before the first feature.
      First run green on both jobs at github.com/DarkCodeGD/moltrex (2026-11-28)
      The headless core tests also run on `windows-latest`, so Linux-only code can't creep into
      `core/` long before the Windows release (D15)
- [x] Architecture guard: 4 import-linter contracts (core is pure, UI only through the core,
      nothing imports the UI, backends are independent). A planted bad import broke 3 of them (2026-11-28)
- [x] **Sandbox spike** (2026-11-28, D18): ✅ Firefox 161 and Brave .rpm, full round trip, with a
      repeatable headless runner in `spikes/native-messaging/`. Snap and Flatpak browsers aren't on the
      owner's machine and move to Phase 10 with GNOME/Ubuntu. Original scope: a hello-world extension and host stub exchange one message with a running
      app from Firefox (.rpm/.deb), Firefox Snap, Firefox Flatpak (xdg-native-messaging-proxy,
      new in Firefox 157), Chrome (.deb/.rpm) and Chromium/Brave Flatpak. Write the matrix of what
      works into DECISIONS.md. *Why now: if Flatpak Chromium can't use native messaging, a
      localhost fallback transport changes the IPC design (D6).*
- [x] **Torrent spike** (2026-11-28, D17): ✅ libtorrent 2.1.3 on Python 3.13 resolved a magnet
      in 3 s; ❌ no wheel for 3.14, so Python is pinned to 3.13. Original scope: `pip install libtorrent` (or the distro's python3-libtorrent) works on
      the chosen Python version on Fedora and Ubuntu, and a magnet resolves metadata. *Why now:
      it may pin the Python version or the packaging format.*

**Done when:** CI is green on a trivial test, import-linter runs in CI, and the browser matrix and
libtorrent findings are recorded as Accepted decisions (recorded: D17, D18).

## Phase 1 — Core and HTTP engine (headless) ✅ (2026-11-29)

Everything is built and tested without Qt, so the engine is proven before any UI depends on it.
Items are in build order: each one uses the ones above it.

- [x] Logging + async test setup (2026-11-28): `core/redact.py` is the single scrubber (cookies,
      auth headers, signed-URL params, URL passwords, bearer tokens), applied to the final
      formatted text including tracebacks. Private 0600/0700 rotating logs in
      `~/.local/state/moltrex/log`, `--debug` / `MOLTREX_DEBUG`. pytest-asyncio, `FakeClock`, and an
      autouse fixture that gives every test a throwaway HOME
- [x] Settings (D19, 2026-11-28): `core/settings.py` is a typed model where each option declares
      its default, rule and help text. Forgiving on load (a bad value falls back to its default
      with a plain warning), strict on change (`with_changes`, all-or-nothing).
      `store/settings_file.py` uses tomlkit and keeps comments and unknown keys; atomic 0600
      writes (`store/atomic.py`); a broken file is moved aside, never overwritten; a newer
      file's version is never lowered. First run writes a commented file
- [x] `Job` model and state machine (2026-11-28): immutable snapshots (safe to hand across threads,
      D2), a transition table checked for all 36 state pairs, FAILED always carries a `JobError`,
      and cancel is removal rather than a state
- [x] `Downloader` interface (D5, 2026-11-28): **pause = cancel the task, resume = run again from
      the checkpoint**, so one code path covers pause, quit and crash recovery. Metadata, progress
      and checkpoint events; `DownloadError` with a `JobError` and a retryable flag; `discard()`.
      `tests/contract.py` is a reusable contract suite that every backend must pass (mutation-tested:
      it catches a backend that silently restarts). The scheduler tests (Round B) use `FakeDownloader`
      to prove the queue never sees backend details
- [x] `CoreAPI` (D2, D22, 2026-11-28): add / pause / resume / cancel / remove / pause-all /
      resume-all / reorder / move / list / get / settings, events through `subscribe()`;
      `CoreRunner` gives other threads one typed door; `app.open_core` wires SQLite +
      settings.toml, and the queue and settings survive a restart
- [x] SQLite store (D20, 2026-11-28): `core/store.py` defines the `JobStore` protocol and
      `store/sqlite.py` implements it. WAL + `synchronous=FULL`, append-only migrations in
      `user_version`, a newer DB refused and untouched, a corrupted DB quarantined with a fresh
      queue started, 0600 files (-wal/-shm included), lock-guarded for threads
- [x] Scheduler (D21, 2026-11-28): `max_simultaneous` (changes live, never interrupts), live
      per-host cap (`HostLimiter`), reorder/move without preemption, start-paused, retry with
      capped backoff from the checkpoint, crash recovery, ~5/s throttled progress, persist→announce
- [x] Integration test server (2026-11-28): `tests/integration/server.py` serves any `*.test`
      host through `FakeDns` (offline, real cross-host semantics) with no-Range, slow, drop(-once),
      lying-length, no-length, gzip, redirect, status, cookie/auth-gate modes; self-tested
- [x] HTTP engine (D23, 2026-11-28): probe-as-first-segment, dynamic splitting (pure planner,
      300 random schedules), preallocated per-job `.part`, disk thread pool, fsync-then-checkpoint,
      no-Range fallback, reconnect-with-progress, size-change restart, never overwrites, no
      decompression, slot follows cross-host redirects; passes the D5 contract suite
- [x] Redirects without leaks (D24, 2026-11-28): hand-followed redirects (≤ 20, http(s) only),
      browser cookies in a per-download jar pinned to their host/domain/path/secure (never a raw
      `Cookie:` header, never stored), credentials + URL passwords bound to the first origin,
      `strict-origin-when-cross-origin` Referer; GitHub → CDN chains checked from the server side
- [x] Proxy support (D25, 2026-11-28): HTTP(S) via aiohttp, SOCKS4/5/5h via aiohttp-socks (curl's
      DNS semantics), passwords only to the proxy and never logged, plain errors (unreachable =
      retry, refused = stop), a proxy change never breaks running downloads; tested against real
      in-process SOCKS and HTTP proxies. `system` mode is fed by Phase 2's detection
- [x] Pause/resume with validation (D26, 2026-11-28): resumed probe sends If-Range (strong ETag,
      else Last-Modified); every resumed or extra-connection response is checked by ETag, then
      Last-Modified, then size; a change restarts from zero with full multi-connection, never
      stitching two builds; CDNs that ignore If-Range are caught too
- [x] Crash safety (D27, 2026-11-28): fsync-then-checkpoint every 3 s, recovery on startup, a job's
      folder pinned at first start; a real process running `app.open_core` is kill -9'd
      mid-download, every checkpointed byte is verified in the .part, and the next start resumes
      (no restart) to a byte-identical file
- [x] Filename resolution (D29, 2026-11-28): Content-Disposition (RFC 6266/5987, plus the usual
      rule-breaking), then the URL, then the MIME type; portable sanitising on every OS
      (fuzzed, idempotent); collisions become `name (1).ext` with a move that never overwrites
- [x] Auto-organise (D30, 2026-11-28): per-type folders (Videos, Music, Pictures, Documents,
      Archives, Programs, Disk images, Models, Other), rules in `[organise]` settings; sorted in
      the final move, only when Moltrex chose the folder, survives kill -9, never fails a download
- [x] Error taxonomy (D12, D31, 2026-11-28): 23 `ErrorKind`s, one table of plain message + action +
      `Fix` button; backends pick only the kind and keep raw details; stored values frozen and
      unknown ones degrade. (The FAT32 check *before starting* lands with the disk-space item.)
- [x] Disk-space check (D32, 2026-11-28): free space (+64 MiB spare) and FAT32's 4 GB limit checked
      before the first byte; the space then really reserved with fallocate(2), so parallel
      downloads can't oversubscribe a drive
- [x] HTTP auth (D33, 2026-11-28): a 401 announces `LoginNeeded` and `CoreAPI.log_in` retries; Digest
      preferred (password never sent), Basic only when asked, the login bound to one site and
      kept in memory only; the UI prompt lands in Phase 2
- [x] Global speed limit (D34, 2026-11-28): a shared token bucket with debt, applied after each read
      so TCP slows the sender; live changes felt within 100 ms; buffers also flush after 0.5 s so
      slow downloads show progress
- [x] `docs/ARCHITECTURE.md` (2026-11-29): layers and import rules, threads, the life of a download,
      where state lives, which test enforces which golden rule, where to start reading

**Done when:** `tests/integration/test_http_engine.py` passes, driving the engine only through
`CoreAPI`: a 1 GB file downloads over 8 connections, survives a kill -9 and resumes to a
byte-identical result, each simulated server failure maps to the right `ErrorKind`, and cookies
never reach a different host on a redirect.

## Phase 2 — Desktop app ✅ (2026-12-03)

**Blocker:** the design direction (Open questions) must be settled with the owner first. The
core follow-ups below don't depend on it and can land while the design pass runs.

**Core follow-ups from the Phase 1 gate** (each one is needed by a screen below):

- [x] A pause or quit during the final move no longer re-downloads the file (D36, 2026-11-29): the
      move is the commit point; the cancel is absorbed and the job ends DONE (Remove keeps the
      file); a failed move still pauses
- [x] `CoreAPI.restart(job)` and `CoreAPI.change_folder(job, folder)` (D37, 2026-11-29): the partial
      data is deleted and the job starts over (in the new folder, unsorted); every `Fix` button
      on the error card now has a core action behind it
- [x] Busy servers (D38, 2026-11-29): a refused extra connection bows out and the download
      continues on fewer; the last one waits out a brief refusal; `Retry-After` (seconds or a
      date, ≤ 1 h) sets the scheduler's wait, announced as `JobRetrying`
- [x] Per-download speed limit (D39, 2026-11-29): `Job.speed_limit` saved (schema 3), a second
      bucket next to the total one, `CoreAPI.set_speed_limit` felt live (the UI: Advanced and the
      job's context menu)
- [x] One local socket for the app (D35, 2026-11-29): `ipc/` serves `ping`/`show`/`open` on
      `$XDG_RUNTIME_DIR/moltrex/moltrex.sock` (0700/0600) with native messaging's framing; an
      instance lock decides who serves; `moltrex <url>` forwards to the running app (Windows:
      a named pipe, with the Windows release after 1.0)

**The app**

- [x] Design pass (D40, D41, 2026-11-29): Qt Quick with our own components; the three-panel
      window, Obsidian & Ember / Ash themes, states, type, motion, icons and wording in
      `docs/DESIGN.md`, approved from interactive mockups. The Add dialog, Settings and first-run
      screens are designed in QML as they're built (owner's call)
- [x] Qt shell with the core on its own asyncio thread behind `CoreAPI` (D2), and an event bridge
      that emits Qt signals at a throttled rate: numbered events, progress batched every 200 ms,
      Python view models, clean quit on SIGTERM/Ctrl+C (D40)
- [x] Single instance: a second launch focuses the running window (Wayland activation token
      passed on), and a `moltrex <url>` launch forwards the URL to it (D35)
- [x] Main window: sidebar | speed graph + list | inspector, wired to the real core: pause,
      resume, two-step cancel, remove, start over, open file / folder, fix buttons, per-download
      speed limit, toasts, keyboard, narrow layouts (D40, D41)
- [x] "Add download" dialog (D42, 2026-11-29): paste links in any text (found and counted as you
      type), save to the sorted download folder, a category's folder or any folder, a name for
      a single link, add paused
- [x] Drag & drop onto the window (D42, 2026-11-29): links (a browser's, or any text with links)
      open the Add dialog with them in, Enter adds; a dropped file or plain text says why
      nothing happened. No extension needed (so no login cookies). Trays take no drops (D44)
- [x] Search and filter (D43, 2026-11-29): state and category in the sidebar (combined), search
      by name or website; the Finished view is the history, with "Clear history" (one store
      write) and "Also move their files to the Trash", plus "Move file to Trash" per entry
- [x] Username/password prompt (D52, 2026-12-03): opens by itself, one site at a time, one
      answer serves every download waiting on that site, refusals say so; "Remember for this
      site" in the Secret Service (checked on KWallet), a refused saved login is deleted
- [x] Start on login (D45, 2026-11-29): the XDG autostart entry is the setting (System
      Settings' switch counts), off by default, runs `--background`; the switch is in
      Settings → Behaviour
- [x] App icon (D47, D48, 2026-11-29): "Volcano", lava pouring from the crater as a download
      arrow; a bold mark for 16-32 px and a detailed one above; window, tray and header use it;
      `scripts/render_icons.py` builds the hicolor tree (16-512 px, scalable, symbolic)
- [x] First run and empty states (D53, 2026-12-03): a welcome card in the empty list (where files
      go, Add link, Change folder…, the Ctrl+V/drop tip) until Hide or the first download; each
      empty view says what it's for; Ctrl+V on the window opens the Add dialog
- [x] Tray icon (D44, 2026-11-29): left click shows or hides the window; menu with Show, Add
      link…, Resume all, Pause all, Quit; the summary and speed as its tooltip. Closing asks
      once ("Keep downloading in the background?"), remembered as `app.close`; with no tray,
      closing quits. `--background` waits in the tray. Trays take no drops (the spec has no
      such call): see the clipboard item. The GNOME fallback is in Phase 10 (D16)
- [x] The Add dialog picks up the links on the clipboard when it opens, selected so typing or
      pasting replaces them, marked "from the clipboard"; read only then, never watched, and
      never on a drop (D44, 2026-11-29)
- [x] Settings (D46, 2026-11-29): one page, sections Downloads · Speed · Behaviour, then
      Advanced: File types · Connections · Network & proxy · Troubleshooting; applies at once
      through the core, shows only saved values, ↺ to the default, plain reasons for refused
      values; the theme is saved (`app.theme`)
- [x] The desktop's proxy (D49, 2026-12-03): KDE's setting, then `*_proxy`, read fresh per
      download and asked per address (so `no_proxy` works); Settings says what it is. PAC
      scripts aren't run (the environment, else direct). The theme already follows the desktop
      (D41)
- [x] Keeps the computer awake while downloads run (D50, 2026-12-03): the portal's suspend-only
      inhibitor through jeepney, held at once, let go 15 s after the last download; the opt-out
      is a switch in Settings → Behaviour (a plain choice, not an Advanced one)
- [x] Error display (D51, 2026-12-03): the sentence, its fix button and the raw facts under
      "Details"; every fix but "Sign in…" (the next item) works: Proxy settings… opens
      Network & proxy, Copy a bug report copies a scrubbed report; "Try again" sits beside
      fixes done outside Moltrex (a full drive is freed up, not fixed by a button)
- [x] All user strings go through `tr()` (D54, 2026-12-03): QML `qsTr`, the UI's Python
      `translate()`, the core's words marked without Qt (`QT_TRANSLATE_NOOP`, `Plural`) and
      shown with `say()`; `scripts/translations.py` keeps `translations/moltrex.ts` (a test
      fails when it's stale) and builds `.qm` files, loaded for the desktop's language; a
      pseudo-translation of the real window fails on any word that skipped `tr()`

**Done when:** a pytest-qt smoke test adds, pauses, resumes and completes a download through the
UI, the window stays responsive (no frame over 50 ms) with 200 queued jobs and 10 active ones,
and idle memory in the tray stays under 150 MB RSS, all verified on Fedora KDE Plasma (Wayland).

## Phase 3 — Browser takeover ✅ (2026-12-18)

Cookie storage is settled (D56); the Phase 0 spike settled native messaging for .rpm browsers
(D18), and the Flatpak fallback waits until Phase 10.

**Follow-ups from the Phase 2 gate** (2026-12-03):

- [x] Queue order in the window (2026-12-03): "Start next", ↑ and ↓ (Ctrl+Up/Down) on a
      waiting download, stepping past the next *waiting* one through `CoreAPI.move`, with its
      place in line; the views sort by a queue-rank role, so a move glides instead of
      rebuilding the list and the inspector
- [x] The window opens at the size it was closed at (2026-12-03): size and "maximized" in
      `~/.local/state/moltrex/window.json` (state, not a setting), saved on hide and on quit; a
      maximized window keeps its normal size; a broken file means the default size (Wayland
      doesn't let apps place windows, so size only)
- [x] `docs/ARCHITECTURE.md` caught up with Phase 2's UI (2026-12-03): a "ui/, file by file"
      table (Shell.qml and the lazy window D55, logins D52, words D54, keep awake D50, the
      window's size), `platform/`'s services, the keyring and portal worker threads, and where
      the new state lives

**The browser bridge**

- [x] Design pass (2026-12-03, mockups on https://claude.ai/artifact/4bu3zyP4kRcJKimZXbyLwm,
      chosen by the owner): Moltrex asks in its own window while the browser's copy waits
      paused, with "Download without asking" + an undo notification as the other mode (D57);
      Moltrex owns the rules, the extension caches them (D58); `docs/DESIGN.md` "The browser"
- [x] `docs/PROTOCOL.md` and `docs/protocol.schema.json` (2026-12-03, D59): sessions on D35's
      socket opened by `hello`/`welcome` with version negotiation and feature names; request
      ids so a question can take minutes; catch/caught/withdraw, add, rules (pushed by the
      app, D58), status, open_page for the expired-link refresh; the host checks only the
      envelope and the app parses everything (`ipc/protocol.py`); connections on demand, and
      the host starts Moltrex only when an action needs it. `tests/ipc/test_protocol_doc.py`
      keeps the document, the schema and the parser in step. *Frozen once in the stores.*
- [x] Native-messaging host stub (2026-12-03, D59): `moltrex-nmhost` relays frames both ways
      between the browser and the app's socket, checking framing and envelope; only Moltrex's
      extensions get through; it starts `moltrex --background` only when `hello` asks
      (`start`), and a background second launch only pings, so two browsers starting Moltrex
      at once never pop the window; stdout carries nothing but frames, and it ends with
      `os._exit` (a normal shutdown can abort on the stdin reader's lock). The app's socket
      gained sessions: no idle timeout, late replies, pushes, ended cleanly on quit
- [x] Manifest installer (2026-12-03, D60): `platform/native_messaging.py` writes, checks,
      repairs and removes the manifest for Firefox (`~/.mozilla/native-messaging-hosts` even on
      the XDG layout, never `~/.mozilla/firefox`), Chrome, Chromium, Brave, Edge and Vivaldi,
      only for browsers that have run here, at every start (off the main thread). Chromium's
      dev id is pinned by `extension/chromium-dev-key.txt` (private key destroyed). Verified
      end to end: headless Firefox 161 and Brave reach the real `moltrex-nmhost` through the
      installed manifests and get welcome, status and a pushed rules event. The "Check browser
      connection" button moves to Settings → Browser, with the rules
- [x] Dev loading with no accounts (2026-12-04, D61, D62): `extension/` is one TypeScript MV3
      source built by esbuild for Firefox (event page, Gecko id) and Chromium (service worker,
      pinned key); `npm run dev:firefox` / `dev:chrome` rebuild and reload through web-ext,
      which loads into stable Chrome over the DevTools protocol; Chrome reads the host manifest
      from its profile folder, so the dev profile gets a copy (D62). The first module is the
      bridge client (on-demand port, hello/welcome, ids, five quiet minutes). Dev builds say
      hello once at startup: verified connecting in Firefox 161, Brave and Chrome 158. CI runs
      `npm ci` (no install scripts) and `npm test` (tsc, vitest, Firefox's linter) through
      `scripts/check.sh`; Dependabot watches the packages. No store work before Phase 10
- [x] The app's browser side (2026-12-04, D63): the rules live in settings.toml's `[browser]`
      section (lists as words, sites in an always and a never list, sizes in KiB), mapped to and
      from the protocol's rules object by `browser/rules.py`; `browser/side.py` serves every
      session from one worker thread: the welcome's features (`rules`, `status` until catching
      lands) and rules, `get_rules`, `set_rules` saved and pushed once to every other browser,
      changes made anywhere else pushed to all, and the popup's `get_status`. Session writes
      time out after 5 s, so a browser that stops reading ends its own session instead of
      stalling the app
- [x] "Download with Moltrex?" (2026-12-04, D57, D64): `QuestionWindow.qml`, a small window of
      Moltrex's own built the first time a question comes (a tray start asks without building
      the main window), from the Add dialog's parts (`SavePlace.qml`, shared now): the file, its
      size and kind, where it goes and the room left after it (a file that won't fit says so in
      the warning colour), "Do the same for <site> from now on", Enter / Esc / ×. Asked through
      `ui/questions.py` from any thread, one at a time, "N more waiting"; a withdrawn catch leaves
      quietly; closing Moltrex lets the browser have every download still waiting. Screenshots in
      both themes checked (the mockup's ISO, a long name with one waiting, a file too big)
- [x] Catching, end to end (2026-12-04, D57, D65): the extension judges with the cached rules,
      pauses the browser's copy and sends `catch`; the app judges again, asks through the
      question window (or takes it), and the browser's copy is cancelled and erased, or resumed.
      One rule order on both sides, bound by `docs/protocol-rules-cases.json`. Moltrex downloads
      `final_url`. No download is left paused for good. `scripts/e2e_catch.py` passes in real
      Chrome 158 and Firefox 161
- [x] Cookies, referrer, user agent and language cross with a catch (2026-12-04, D56, D65):
      only the cookies for the download's own addresses, checked again by the app; saved in the
      queue's own cookie table, which the database itself empties when the job is done or
      removed, so a logged-in download survives a reboot
- [x] Closing the question window (× or Esc) lets the browser have it but makes no rule, even
      ticked; only the two buttons do (2026-12-04, D64): `Questions.dismiss()`, both paths tested
- [x] **Dogfood setup** (2026-12-04): `docs/DOGFOOD.md` (setup, how it behaves, what to try,
      the log and how to report a bug). The menu entry (`scripts/install_dev_launcher.py`) and
      "Start Moltrex when I log in" already run the checkout. `npm run sign:firefox` signs the
      release build unlisted on AMO with the owner's own API keys, as `x.y.z.<commit count>`,
      with the source attached. Chrome and Brave load `dist/chromium` unpacked (the pinned key
      keeps the id). From now on, every round starts with the owner's bug reports before new
      items
- [x] Toolbar popup and options page (2026-12-04, D58, D67): connected / not running / not
      installed, "Catch downloads", this site's Ask · Always · Never, three rows of what's
      downloading, Open Moltrex and Rules…; the options page edits every rule through the app
      and rests while Moltrex isn't running. Both ask the background, never a port of their own.
      `scripts/e2e_catch.py chrome` drives both pages in real Chrome
- [x] Rules in the window (2026-12-04, D68): Settings → Browser has every rule the options
      page has (minimum size in MB, types, Always / Never sites, bypass key, right-click entry,
      private windows), saved through the core and pushed to every browser; "Check browser
      connection" lists each browser that has run here as Connected now / Set up just now /
      Ready, repairing manifests as it checks. Manifest writes no longer race the start's set-up
- [x] Context menu (2026-12-04, D69): "Download link with Moltrex" on http(s) links, shown
      as `context_menu` says; sends `add` with the link's own cookies and the page as referrer,
      past every catching rule, except a private window's link while `private_windows` is off;
      when Moltrex refuses or can't be reached, the browser downloads it.
      `scripts/e2e_catch.py chrome` fires a real click in Chrome
- [x] The bypass key works (2026-12-04, D70): a ~1 KB content script on every page sees a real
      click with the key held (`isTrusted`, the exact combination) and the background leaves the
      next download within 15 s to the browser. `scripts/e2e_catch.py chrome` Alt-clicks a link
      for real and checks Moltrex never fetches it
- [x] Expired-link refresh (2026-12-17, D73): "Get a new link" opens the download's page, and the
      next click on it continues the same file, without a question and whatever the rules say; a
      sign-in page never replaces a partly downloaded file. `scripts/e2e_new_link.py` passes in
      real Chrome and Firefox
- [x] Fallback when the app is not installed or not reachable (2026-12-04, D71): the browser keeps
      or downloads the file, and the extension says why once per reason per browser session: an
      orange "!" on its icon, the reason in the popup (not installed, didn't start, versions
      apart, a failure in Moltrex, Moltrex's own refusal, a private window).
      `scripts/e2e_catch.py chrome` checks a real refusal marks the icon and the popup says it

**Done when:** a manual test matrix (Firefox .rpm, Brave .rpm and Chrome .rpm on Fedora KDE; Snap
and Flatpak browsers are tested in Phase 10, D16/D18) passes on a logged-in download, including
one resumed after a restart, and a protocol fuzz test sends
malformed messages that never crash the host or app.
*Met 2026-12-17; see "Done-when test" in Current status.*

## Phase 4 — Integrity checking

**Follow-ups from the Phase 3 gate** (2026-12-18, Round U; approved by the owner):

- [ ] 🚨 **Downloads from a form (POST) stay in the browser.** Proven in real Firefox with "take"
      on: a page with `<form method="post">` answers with a 2,000,009-byte CSV attachment, and a
      plain GET of the same address gives a web page. Moltrex GETs it, saves the 32-byte page as
      `invoices-2026.csv`, and the browser's good copy is erased. PROTOCOL.md ("Downloads that
      stay in the browser in v1") promises otherwise, but `catchable()` in
      `extension/src/catcher.ts` never checks and the extension has no `webRequest` permission.
      With a real-browser test
- [ ] The safety net behind it: when the first answer plainly isn't the file the browser had (a
      web page instead of it, a very different size), the download fails with a plain sentence
      instead of being saved under the file's name. `_is_web_page_instead` (D73) only covers
      resumed downloads. The same would happen with links that work only once
- [ ] "You already have this one": adding or catching a link that's already in the list says so
      and offers the existing download, or a second copy on purpose. Today the same link three
      times is three downloads
- [ ] `npm run sign:firefox` opens Firefox's install prompt for the new `.xpi` by itself, so an
      add-on update is one command for the owner
- [ ] An expired link is first retried by itself with the address before the redirect (`url`, not
      `final_url`; a GitHub release gives a fresh link that way), and only then asks for a new one
      (D73)
- [ ] Cleanup: the open Dependabot updates (#2 to #5), and this file's finished phases collapsed
      to a few lines each (the detail is in git and DECISIONS.md)

**Settle first** (before the items below):

- [ ] Where the check sits, as a decision entry: check, then move (D11). Today the HTTP engine moves
      and sorts the file before the core hears it's done, and the cookies are wiped at DONE,
      though a sidecar behind a login needs them. Covers pausing or quitting during a check of a
      50 GB file and recovery after a crash (`VERIFYING` allows only DONE and FAILED now, and
      `Scheduler.start` leaves it to this phase), where a mismatched file is kept, and the store's
      migration
- [ ] Design pass: mockups for the owner to choose from, for Verified / No checksum / Mismatch in
      the list, the inspector and the mismatch card. Drawn icons with words, no emoji
      (DESIGN.md has nothing on integrity yet)

**The checks**

- [ ] Checksum discovery: sidecars (`.sha256`, `.sha512`, `.md5`, `.sha256sum`), SUMS files in the
      same folder (`SHA256SUMS`, `CHECKSUMS`, `*.DIGESTS`, Linux Mint's `sha256sum.txt`,
      Fedora's `…-CHECKSUM`, whose name has to be found in the folder's listing), GitHub release
      asset digests, Hugging Face LFS sha256, and hashes the extension spots on the referring
      page. Checked live 2026-12-18: GitHub's release API gives `"digest": "sha256:…"` per asset,
      and Hugging Face's `/resolve/` redirect carries the sha256 in `x-linked-etag`. Reading the
      page would change D70's promise that the content script reads nothing: decide that then
- [ ] Hashing runs in a worker with progress and no full-file read on the UI thread. Hashing starts
      early for contiguous prefixes, so a 50 GB model doesn't wait for a full second pass
- [ ] Labels: 🟢 Verified, ⚪ No checksum, 🔴 Mismatch, each with a plain explanation of what it does
      and doesn't mean (golden rule 7)
- [ ] 🔴 Mismatch: the file is quarantined (not organised, not auto-extracted, not installable),
      and one click re-downloads it
- [ ] Manual check: paste or drop a hash for any finished file
- [ ] Integrity sits in the pipeline before the "done" plugins, so extract and install never run on
      a mismatch

**Done when:** tests verify a real Fedora/Ubuntu ISO-style SUMS layout, a GitHub release asset and
a Hugging Face file against fixtures, and a corrupted byte produces 🔴 and blocks auto-extract.

## Phase 5 — Plugin host and quick wins

- [ ] Plugin hook API for first-party plugins (D9): lifecycle hooks (on_added, on_completed,
      on_verified, on_failed), settings schema, per-job opt-out. `docs/PLUGINS.md` documents it
- [ ] 🔔 Done notifications (freedesktop notifications through `platform/`), with actions to open
      the file or the folder
- [ ] "Let the browser have it" on the notification for a download taken without asking (D57,
      DESIGN.md "The browser"): designed in Phase 3, never built, and it needs the notifications
      above
- [ ] 📦 Auto-extract for zip, tar.* and 7z (plus rar where `unar`/`unrar` exists), with zip-slip,
      absolute-path and symlink rejection, `tarfile` `data` filter, a size/ratio bomb limit, and
      extraction into a folder named after the archive
- [ ] 🎬 Convert video: 3–5 plain presets ("Smaller file", "Plays everywhere (MP4)", "Audio only
      (MP3)") through ffmpeg, with ffmpeg detected and install guidance shown when it's missing
- [ ] Each plugin can be switched off in settings, and a crashing plugin never fails the download

**Done when:** a downloaded archive extracts safely (the malicious-archive test suite passes), a
notification fires on completion, and a preset conversion runs end to end.

- [ ] What a public preview needs, moved up from Phase 10 in a basic form: an installer normal
      users can run, and the extension installable by them (the route is an open question)

**Preview release 0.5:** after the Phase 5 gate, ship a public preview covering HTTP, the
extension, integrity and quick wins, to get real users before the bigger backends.

## Phase 6 — Video backend (yt-dlp)

**Blocker:** the yt-dlp delivery and update model (open question). yt-dlp breaks often, and
distro packages lag behind. Check yt-dlp's current runtime needs at the start of the phase (it now
needs an external JS runtime such as Deno for YouTube).

- [ ] `YtDlpDownloader` backend as a subprocess with JSON progress (D8): pause = kill and resume
      with `--continue`, and the queue sees the same events as HTTP
- [ ] Format picker in plain words: "Best", "1080p", "720p", "Audio only", with the real choices
      behind "Advanced"
- [ ] The extension offers "Download this video" on pages yt-dlp supports and passes cookies for
      members-only or age-gated content
- [ ] Playlists become a group of jobs with select-all / select-some
- [ ] Self-managed yt-dlp updates (and its JS runtime), with "video sites changed, updating…" shown
      as a friendly state rather than an error

**Done when:** a single video, a 1080p merge (ffmpeg) and a 3-item playlist download through the
queue with pause/resume, and a forced yt-dlp failure shows a plain error.

## Phase 7 — Images

- [ ] Page scanner in the extension: `<img>`, `srcset` (largest), CSS backgrounds, links to images,
      lazy-load attributes
- [ ] Gallery picker in the app: thumbnails, filters (minimum size, dimensions, type), select-all,
      near-duplicate collapse, and a destination folder named after the page
- [ ] `GalleryDlDownloader` backend (subprocess, GPL-2.0, D8) for social and gallery sites, with
      browser cookies passed through

**Done when:** scanning a test gallery page lets the user filter out thumbnails and icons, and
downloads the full-size images as one grouped job, and a gallery-dl site downloads through the
same queue.

## Phase 8 — Torrents (libtorrent)

**Blocker:** the Phase 0 torrent spike result.

- [ ] `TorrentDownloader` backend: magnets and .torrent files, with one libtorrent session per app
      and resume data stored in `backend_state`
- [ ] File selection dialog before the download starts (metadata first for magnets)
- [ ] Quiet seeding defaults: an upload cap, then stop at ratio 1.0 or after 30 minutes, whichever
      comes first, shown in plain words and editable under Advanced
- [ ] The extension and system catch magnet links (`x-scheme-handler/magnet`) and .torrent
      downloads
- [ ] Port and NAT handled automatically (UPnP/NAT-PMP), with a plain "Connections may be slow"
      hint when no peers can reach us

**Done when:** a public-domain test torrent (e.g. a Linux ISO) downloads selected files, survives
an app restart mid-download, verifies through libtorrent's piece hashes (shown as 🟢), and stops
seeding at the limit.

## Phase 9 — Smart features: link detector, GitHub, save webpage, one-click install

- [ ] 🕵️ Link detector: the extension collects candidate links with their context (domain vs page
      domain, file extension, ad-network hosts, button text, size hints, redirect chains). Scoring
      in `linkscan/` produces "Looks real" / "Unsure" / "Looks like an ad" labels with reasons.
      Tested against a fixture set of real download pages
- [ ] 🐙 GitHub downloader: repo zip, and "right release for my system" (picks an asset by
      arch, distro family and format preference with reasons, uses API digests for integrity,
      respects rate limits without a token)
- [ ] 🖥️ Save webpage: the extension captures the page (MHTML through Chromium `pageCapture`,
      single-file HTML in Firefox), and Moltrex files it like any other download
- [ ] 💿 One-click install: .deb/.rpm through PackageKit (`pkcon install-local` / D-Bus) with the
      system's own auth prompt. AppImage goes to `~/Applications` with chmod and a desktop entry.
      Install is refused on 🔴, and ⚪ gets a stronger warning

**Done when:** the detector labels ≥90% of the fixture set's real download buttons "Looks real"
and none of the known ad buttons "Looks real", the GitHub picker chooses the right asset for
5 fixture repos on x86_64 and aarch64, and a test .rpm installs through PackageKit.

## Phase 10 — Launch prep

- [ ] .rpm and .deb built in CI (nfpm, D13) with a self-contained venv in `/opt/moltrex`, a desktop
      entry, the magnet handler and system-wide native-messaging manifests. Uninstalling removes
      everything except the user's downloads and queue
- [ ] `install.sh` from GitHub Releases: a per-user install into `~/.local` with no root (except
      optional distro packages such as ffmpeg through dnf/apt, with a prompt), browser manifests in
      the user's profile dirs, an `uninstall.sh`, and the same script for updates. The script is
      short and readable, and checks its own download against SHA256SUMS
- [ ] Every release publishes `SHA256SUMS` for its assets, so Moltrex's own integrity checker shows
      🟢 when you download Moltrex with Moltrex 😎
- [ ] Update notice: without a distro repo, the app checks GitHub Releases (opt-out in Advanced)
      and offers "A new version is ready" with a one-click update for script installs and a download
      for .rpm/.deb installs
- [ ] Install tests in CI: a clean Fedora and Ubuntu container installs each format, launches
      headless, registers the native-messaging host and uninstalls cleanly
- [ ] Extensions made installable for normal users, by the route chosen in Open questions (free
      Linux route or the stores), with a privacy policy explaining cookie use. *Deliberately left
      until the app works properly (owner, 2026-11-28).*
- [ ] License audit of bundled and invoked tools (gallery-dl GPL-2.0, ffmpeg builds, libtorrent,
      PySide6 LGPL) and a NOTICE file
- [ ] First-run "Connect your browser" step, using the extension route chosen in Open questions
      (the rest of first run lands in Phase 2)
- [ ] Beyond KDE (D16): GNOME support (no tray by default, so keep running through a small window
      or offer the AppIndicator extension; GNOME notification quirks), plus full test passes on
      Fedora Workstation (GNOME) and Ubuntu, including Snap Firefox and Flatpak browsers through
      `spikes/native-messaging/run-spike.sh`
- [ ] Accessibility pass: keyboard navigation, screen-reader labels, and colour that is never the
      only signal (the 🟢⚪🔴 labels carry text too)
- [ ] Bug report for the whole app: one button (Settings → Troubleshooting) that copies the
      recent log with cookies and headers scrubbed (golden rule 4). A failed download's
      "Copy a bug report" already exists (D51), without the log
- [ ] `SECURITY.md` + GitHub private vulnerability reporting enabled (the repo is public, and the
      app handles cookies)
- [ ] User guide (docs/ or site), written once the UI settles
- [ ] Release gate: every bullet of "Moltrex 1.0" is verified true, through this checklist. It's a
      final exam, not the only one: each round keeps testing as it goes, so this should mostly
      confirm things, not discover them.
  - [ ] **Repeat runs:** the full suite on Linux and Windows CI, at least 5 runs back to back with
        no flaky failures
  - [ ] **Mutation sweep across the whole codebase**, not just the module each round touched:
        every surviving mutant is either killed by a new test or noted as harmless
  - [ ] **Long fuzz runs:** filenames, Content-Disposition, WWW-Authenticate and segment
        schedules, at millions of cases instead of thousands
  - [ ] **Soak test:** hundreds of downloads (all backends, mixed sizes, pauses, failures) over
        several hours, with memory, open files, threads and disk use flat at the end
  - [ ] **Performance:** a fast connection saturated with modest CPU; the UI smooth with 1,000
        items in the queue; startup time measured
  - [ ] **Security review** of the whole app (secrets in logs and bug reports, the browser bridge,
        plugins, file names from servers) plus an audit of dependency vulnerabilities and licences
  - [ ] **Real sites:** GitHub releases, distro ISOs, SourceForge, cloud-drive-style links, sites
        that need a login or cookies, a video (yt-dlp), an image gallery (gallery-dl), a torrent
  - [ ] **Real failures, by hand:** network cable pulled mid-download, laptop suspended and
        resumed, a full disk, a FAT32 USB stick, Moltrex killed mid-download, a reboot
  - [ ] **Clean installs:** .rpm, .deb and install.sh on fresh Fedora and Ubuntu VMs; the
        extension on Firefox, a Chrome-family browser and Ubuntu's Snap Firefox; uninstall
        leaves nothing behind
  - [ ] **Accessibility:** keyboard-only use of every screen and a screen-reader pass
  - [ ] **Dogfooding beta:** the owner uses Moltrex as their only download manager for one to
        two weeks, and every issue found is fixed or consciously parked in "After 1.0"

**Done when:** everything in "Moltrex 1.0" at the top is true.

---

## After 1.0

Parked on purpose: valuable, but not needed to ship. Don't start these before 1.0 unless the
user moves one into a phase.

**From the original idea list**

- Cloud share links (Google Drive, Mega, Dropbox): each needs its own resolver and breaks often.
- Send from phone: needs a pairing and relay design.
- Scheduler (start at night, stop at a time), together with "shut down / sleep when downloads
  finish" (IDM and FDM have both; they belong in one design, with a clear confirmation before
  anything powers off).
- Duplicate detection by content (same hash already downloaded). The same link is in Phase 4.
- Release watcher (notify when a GitHub project or ISO publishes a new version). It builds on the
  GitHub plugin.

**Platform and extensibility**

- **Windows release as a `.exe` installer (D15):** the owner's goal for after 1.0. Golden rule 8
  and the Windows CI job from Phase 0 keep it a port, not a rewrite. The work:
  - Frozen app (PyInstaller or Nuitka) wrapped in an Inno Setup `.exe` installer with per-user
    install, Start-menu entry, uninstaller, and the `magnet:` / `.torrent` associations.
  - Native-messaging hosts registered in the registry (`HKCU\Software\Mozilla\NativeMessagingHosts`,
    `…\Google\Chrome\NativeMessagingHosts`, Edge, Brave), and IPC over a named pipe instead of
    the Unix socket.
  - `platform/windows/`: toast notifications, sleep inhibit, paths, `yt-dlp.exe` / `ffmpeg.exe`.
  - Code signing so SmartScreen doesn't scare users off (cost and provider: see D15).
  - One-click install on Windows means running `.exe` / `.msi` installers instead of PackageKit.
- Third-party plugins with a permission system (D9 keeps the hook API first-party until then).
- GPG/minisign signature verification, a real authenticity step beyond checksums.

**Nice-to-haves seen in other download managers**

- Clipboard monitoring for copied links.
- Metered-connection awareness (pause on mobile hotspot).
- Mirrors/multi-source for one file.
- Translations (strings are already `tr()`-ready from Phase 2, D54): with the first one, the
  user's number format and translated category folders (Videos, Music…). The extension's
  pages are still plain English (D67): they move to `_locales` with the first translation.

---

## Open questions

- [x] **License:** GPL-3.0-or-later (D14, 2026-11-28).
- [ ] **Flatpak browser transport:** native messaging through xdg-native-messaging-proxy where it
      works, plus a localhost WebSocket with a pairing token for the rest, or "Flatpak browsers
      unsupported in 1.0"? There are no Flatpak browsers on the owner's machine, so this was moved with GNOME
      support (D16, D18). **Resolve before Phase 10.**
- [x] **Cookie storage for resume after restart:** saved with the download in the 0600 queue
      database, deleted when it finishes or is removed (D56, 2026-12-03).
- [x] **App distribution format:** .rpm / .deb / GitHub install script; no Snap or Flatpak for the
      app (D13, 2026-11-28).
- [ ] **yt-dlp delivery:** app-managed standalone binary in `~/.local/share/moltrex/tools` with
      self-update (leaning this way, since D13 means no distro repo pushes yt-dlp fixes for us) vs
      pip into an app-owned venv vs the system package. **Resolve before Phase 6.**
- [x] **Design direction:** Qt Quick, our own components, the three-panel window and the volcanic
      themes (D40, D41, 2026-11-29). Settings stay plain by default, with a deep Advanced section
      for the qBittorrent-style options.
- [ ] **Extension distribution route:** free Linux route (a signed `.crx` and Chrome's external-
      extension JSON shipped in the .rpm/.deb, plus unlisted Mozilla signing on a free account) vs
      AMO + Chrome Web Store ($5 one-time, needed anyway for Windows and for Snap/Flatpak Chromium).
      **Resolve before Phase 5 ends** (the 0.5 preview
      needs it).
- [ ] **1.0 scope:** ship everything above as 1.0, or call 1.0 after Phase 6 (files + video) and
      deliver images, torrents and the smart features as 1.x? **Resolve before Phase 6.**
