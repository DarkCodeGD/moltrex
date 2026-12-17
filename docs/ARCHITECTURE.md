# Moltrex architecture

A map of the code: what lives where, how a download flows through it, and where to start reading.
The *why* behind each choice is in [DECISIONS.md](../DECISIONS.md) (`Dn` below); the plan is in
[ROADMAP.md](../ROADMAP.md). This describes the code as it is at the start of Phase 3: the core
and HTTP engine from Phase 1 and the desktop app from Phase 2. The browser bridge (Phase 3) and
the other backends come later, and the empty packages for them already exist so the import rules
cover them from day one.

## The picture

```
            Phase 2: Qt UI      Phase 3: browser bridge      Phase 5: plugins      tests
                    │                    │                          │                 │
                    └──── CoreRunner.call(CoreAPI.x, …) ──── or ──── await CoreAPI.x ─┘
                                         │  commands in          ▲ events out
                                         ▼                       │ (EventBus)
 ┌─────────────────────────────── core (pure logic) ─────────────┴──────────────────────────┐
 │  CoreAPI ──► Scheduler ──► Downloader protocol            JobStore protocol ◄── Scheduler │
 │     Job · state machine · settings model · ErrorKind table · filenames · organise rules  │
 │     HostLimiter · SpeedLimiter · Clock · redact                                           │
 └──────────────────────────────────┬──────────────────────────────────┬───────────────────┘
                     implements     │                                  │  implements
                 ┌──────────────────▼─────────────┐          ┌─────────▼─────────────────────┐
                 │ backends/http (HttpDownloader) │          │ store/sqlite (SqliteJobStore) │
                 │ ytdlp · gallerydl · torrent    │          │ store/settings_file           │
                 └──────────────┬─────────────────┘          └───────────────────────────────┘
                                │ uses
        platform/ (paths, disks, instance lock, proxy, sleep inhibit, keyring, trash, autostart)

                app.py: the composition root, the only module that imports everything
```

**The core never imports a backend, the store, the UI or platform code.** It defines small
protocols (`Downloader`, `JobStore`, `Clock`) and `app.py` plugs real implementations into them at
startup. This is what lets the queue stay backend-agnostic (golden rule 1), the UI stay behind
one door (golden rule 2) and Windows be a port, not a rewrite (golden rule 8).

### The import rules, enforced

`./scripts/check.sh` runs import-linter with four contracts (in `pyproject.toml`). A wrong import
fails CI, so these are facts, not hopes:

| Contract | What it forbids |
|---|---|
| Core is pure | `core` importing `ui`, `backends`, `plugins`, `store`, `ipc`, `integrity`, `linkscan`, `platform` or `app` |
| UI only through CoreAPI | `ui` importing `backends`, `plugins`, `store`, `ipc`, `integrity` or `linkscan` |
| Nothing imports the UI | every package except `app` |
| Backends are independent | `backends.http`, `.ytdlp`, `.gallerydl` and `.torrent` importing each other |

`tests/core/test_core_is_portable.py` imports every core module, and CI runs it with the other
portable tests on Windows (D15), so Linux-only code can't creep into `core`.

## Packages

| Package | What it holds | Start with |
|---|---|---|
| `core/` | Everything that decides things: the `Job` model and state machine, the scheduler, `CoreAPI`, events, the settings model, the error table, filename and organise rules, shared limits. No I/O of its own except through injected protocols. | `api.py`, then `scheduler.py` |
| `backends/http/` | The HTTP(S) engine (D4, D23): multi-connection, resumable, crash-safe. | `engine.py`'s module docstring |
| `store/` | SQLite queue (D3, D20) with each download's browser cookies in their own table, dropped by the database itself when the job is done or removed (D56); settings.toml reader/writer (D19), atomic file writes. | `sqlite.py` |
| `platform/` | OS facts and services behind small interfaces (golden rule 8): XDG paths, free space, filesystem type and space reservation (D32), the single-instance lock (D35), the desktop's proxy (D49), keeping the computer awake through the portal (D50), the Secret Service keyring for remembered logins (D52), the browsers' native-messaging manifests (D60), the Trash, the autostart entry (D45), and the desktop's animation speed (KDE's slider, GNOME's "reduce animations"). The keyring and the portal block, so the UI calls them from a worker thread. | `paths.py` |
| `ipc/` | The app's local socket (D35): framing (4-byte little-endian length + JSON, native messaging's own), the versioned messages (`ping`, `show`, `open`, and the browser's, specified in [PROTOCOL.md](PROTOCOL.md), D59), the threaded server and the client a second launch uses. Never imports the core: `app.py` hands it callbacks. | `protocol.py` |
| `ui/` | The desktop app (D40): Qt Quick drawn by our own QML components, fed by Python view models. Talks to the core only through `CoreAPI`. See "ui/, file by file" below. | `window.py`, then `models.py` |
| `browser/` | The app's side of the browser extension (D58, D59, D63): `rules.py` turns settings.toml's `[browser]` section into the protocol's rules object and back; `question.py` is the question asked about a caught download and its answer (the contract with `ui/questions.py`, D64), plus `AskRelay`, which the window lends the question window; `catching.py` judges a catch by the rules and decides what crosses into the core with it (the cookies re-checked, the request info, D65); `refresh.py` recognises a new link for an expired download, and `pages.py` knows which page to get it from (D73); `side.py` is the `ipc.server.Browser` that serves every session (welcome, rules read, changed and pushed, the popup's status) from one worker thread, so a slow core never stalls a socket and a stuck browser never stalls the core. Imports the core's models, never the UI; the core never imports it. | `side.py`'s module docstring |
| `extension/` | The browser extension (D61): TypeScript, MV3, one source built for Firefox and Chromium by `scripts/build.mjs`. `src/bridge.ts` is its whole line to Moltrex; `src/catcher.ts` catches the browser's downloads with it (D65); `src/newlink.ts` opens the page of an expired link (D73). Its own README has the dev loop. | `extension/README.md`, then `src/catcher.ts` |
| `app.py` | The composition root: builds the store, settings, limiter, backends and core; takes the instance lock and serves the local socket, or forwards `moltrex <url>` to the Moltrex that holds it; then shows the window. Qt is imported only then, so `--version` and a forwarding launch stay light. | `open_core()`, `run()` |
| `nmhost.py` | `moltrex-nmhost`, the native-messaging host the browser starts per port (D6, D59): checks the caller, relays frames between the browser's stdin/stdout and the app's socket, starts Moltrex when `hello` asks. Never loads Qt or the core. | `docs/PROTOCOL.md`, "The host stub" |
| `logsetup.py` | Private, rotating log files with every line scrubbed of secrets (the host writes its own `nmhost.log`). | |
| `plugins/`, `integrity/`, `linkscan/`, `backends/{ytdlp,gallerydl,torrent}/` | Empty for now; each arrives in its phase. | |

### core/, file by file

| File | Role |
|---|---|
| `api.py` | **`CoreAPI`**, the single entry point: `add`, `pause`, `resume`, `cancel`, `remove`, `restart`, `change_folder`, `set_speed_limit`, `pause_all`, `resume_all`, `reorder`, `move`, `list_jobs`, `get`, `get_settings`, `update_settings`, `log_in`, `subscribe`, `shutdown` (D2, D22). |
| `runner.py` | **`CoreRunner`**: the core's own thread and asyncio loop, and `call()`, the thread-safe door other threads use. |
| `scheduler.py` | Which queued jobs run, running them through their backend with retries, and recording every outcome (D21). |
| `job.py` | `Job` (an immutable snapshot), `JobState` and its transition table, `JobError`, `RequestInfo`, `SiteLogin`. |
| `downloader.py` | The backend contract (D5): `Downloader`, `DownloadTask`, `DownloadEvents`, `DownloadResult`, `DownloadError`, `LoginRequiredError`. |
| `store.py` | The `JobStore` protocol (D3) and `StoreWorker`, the one FIFO thread all writes go through. |
| `events.py` | Event types (`JobAdded`, `JobChanged`, `JobProgress`, `JobRemoved`, `QueueReordered`, `SettingsChanged`, `LoginNeeded`, `JobRetrying`) and the synchronous `EventBus`. |
| `failures.py` | `ErrorKind` (23 kinds) and the one table of plain message + action + `Fix` button (D12, D31). |
| `errors.py` | Exceptions `CoreAPI` raises at callers, worded for users. |
| `settings.py` | The typed settings model: forgiving on load, strict on change (D19). |
| `filenames.py` | `sanitise()`: names safe on every filesystem, fuzz-tested to be idempotent (D29). |
| `organise.py` | Which per-type folder a file goes into (D30). |
| `limits.py` | `HostLimiter` (connections per website) and `SpeedLimiter` (the total speed limit, D34). |
| `clock.py` | Injectable time, so tests never wait for real seconds. |
| `redact.py` | The one scrubber for cookies, auth headers, signed URLs and tokens (golden rule 4). |
| `words.py` | The core's words marked for translation without Qt (`QT_TRANSLATE_NOOP`, `Plural`, `Words`); the UI shows them with `ui/words.say()` (D54). |

### ui/, file by file

| File | Role |
|---|---|
| `window.py` | `UiSession`: the bridge, models, controller, logins and keep-awake wired to the QML engine (everything but the event loop, so tests can build one), and the window's size between runs; `run_window` owns `exec()`. |
| `qml/Shell.qml` | The QML root: the one tray icon (D44) and the main window, built the first time it's needed (D55). A login start waiting in the tray builds no window: creating one loads the GPU drivers. |
| `qml/Main.qml` | The window: sidebar, speed graph and list, inspector, dialogs, toasts, shortcuts. |
| `qml/QuestionWindow.qml` | "Download with Moltrex?" (D57, D64): a small window of its own, built by `Shell.qml` the first time a browser download is asked about, so a tray start still asks without building the main window. |
| `qml/Moltrex/` | Our component module (`import Moltrex`): `Button`, `JobRow`, `Inspector`, `ErrorCard`, `AddDialog`, `SavePlace` (the "Save to" picker the Add dialog and the question share), `SettingsPage`, `Tray`, `MoltenBar`, the shared animation `Clock`… |
| `bridge.py` | The one road from the core to the Qt thread: events numbered, progress batched every 200 ms. |
| `models.py` | `JobListModel` mirrors the queue from events; `JobFilter` is what a view shows (sidebar group, category, search, or the inspector's one job), sorted by a queue-rank role so a new order is a re-sort, which QML animates, never a rebuild. |
| `controller.py` | `AppController`, QML's one door to `CoreAPI`: actions, notices, totals, settings, the waiting line's order. |
| `logins.py` | The sign-in prompt and "Remember for this site" in the keyring (D52); passwords pass through here and nowhere else in the UI. |
| `questions.py` | The browser's questions (D57, D64): the `browser.question.Asker` the browser side asks through from its thread, one question at a time on the Qt thread; every one still waiting is answered "let the browser have it" when the session ends. |
| `awake.py` | Holds the "don't suspend" request while downloads run (D50). |
| `words.py` | Loads the translation for the desktop's language and translates the core's words (D54). |
| `format.py`, `links.py` | Pure functions: sizes, speeds and times in words; the links found in pasted or dropped text. |
| `theme.py` | Both palettes and the motion tokens, as the `Theme` singleton (D41). |
| `geometry.py` | The window's size and "maximized" between runs, in the state folder. |
| `report.py`, `icon.py` | "Copy a bug report" with nothing private in it (D31, D51); which icon drawing serves which size (D47). |

### backends/http/, file by file

| File | Role |
|---|---|
| `engine.py` | `HttpDownloader` (shared per app: connection pools, disk thread pool, speed limiter) and `_Transfer` (one download: probe, fan out, write, checkpoint, finish). |
| `segments.py` | Pure planner for which connection fetches which bytes (dynamic splitting). |
| `checkpoint.py` | The resume blob: versioned JSON, no secrets, no URL. |
| `redirects.py` | Hop-by-hop redirects that never leak cookies, credentials or logins (D24). |
| `proxy.py` | Direct, HTTP(S) and SOCKS routes (D25). |
| `auth.py` | Answering a 401 with a site login: Digest preferred, Basic only when asked (D33). |
| `naming.py` | The file name (D29) and the final move that never overwrites. |
| `errors.py` | HTTP, network and disk failures mapped to an `ErrorKind`, plus "worth retrying?". |

## Threads and loops

```
main thread (Qt)                       core thread: one asyncio loop               helper threads
──────────────────────────────         ─────────────────────────────────          ─────────────────────
CoreRunner.call(CoreAPI.pause, id) ──► CoreAPI → Scheduler → backends   ──────►   StoreWorker (1 thread,
   returns a concurrent Future          all network I/O (aiohttp)                   FIFO: SQLite writes)
                                        EventBus.emit → subscribers      ──────►   HTTP disk pool (4 threads:
◄── EventBridge: state events as        (must be quick: the bridge only            open, write, fsync, move)
    queued signals, progress batched     numbers them and hands them over)
    every 200 ms (latest per job)
```

- **One loop owns all state.** The scheduler and CoreAPI have no locks: they change in-memory
  state synchronously, before any `await`, so no other coroutine can act on a stale job.
- **Nothing blocking runs on the loop.** SQLite writes go to the `StoreWorker` thread; file I/O
  goes to the engine's disk pool. A slow USB stick or an fsync never freezes other downloads.
- **The GUI thread never waits on the desktop either.** The keyring (whose unlock prompt waits
  for the user) and the sleep-inhibit portal each get one worker thread of their own in the UI
  (`moltrex-keyring`, `moltrex-awake`), so their calls stay in order and the window stays live.
- **Snapshots cross threads, objects don't.** Events carry immutable `Job` snapshots, so the UI
  can keep them without locking.
- **The window never goes back in time.** The bridge numbers every event on the core thread. The
  first snapshot (`list_jobs`) is taken together with the current number, events that beat it are
  replayed only if newer, and a row ignores progress older than the event it last applied: a
  "Paused" can't be undone by a progress batch that was already on its way.

## The life of a download

1. **Add.** `CoreAPI.add(url, request=RequestInfo(...))` makes a `Job` (QUEUED), writes it through
   the `StoreWorker`, *then* emits `JobAdded`. Golden rule 3 in one line: **change memory → await
   the write → announce.** A test checks this at the moment every event fires.
2. **Launch.** The scheduler's `_pump()` starts queued jobs up to `downloads.max_simultaneous`.
   The first start pins the target folder in the same write as RUNNING (D27), so a resume looks
   where the `.part` file actually is, even if the folder setting changed since.
3. **Download.** The scheduler builds a `DownloadTask` (URL, folder, request info, the browser's
   cookies (saved with the job until it ends, D56) and any site login (memory only, D33), plus
   the opaque `resume_state`) and awaits
   `backend.download(task, events)` as an asyncio task. For HTTP:
   - **probe:** the first connection asks for a range starting at the first missing byte;
     the reply shows whether resuming works and the size
   - **validate:** a resume checks ETag, Last-Modified and size (D26); a changed file restarts
     from zero, never stitching two versions together
   - **plan and fan out:** the other connections split the biggest remaining stretch
     (`segments.py`); each takes a `HostLimiter` slot and pays the `SpeedLimiter`
   - **write:** bytes go into one preallocated `.part` file, with space reserved up front (D32)
   - **checkpoint:** every 3 s, fsync and *then* report the cursors, so a checkpoint never
     claims bytes a power cut could lose
4. **Progress.** Backends report progress freely; the scheduler throttles it to about 5 events a
   second per job (`JobProgress`, not persisted). Checkpoints are persisted.
5. **Finish.** The engine stops checkpointing, fsyncs, resolves the name and moves the `.part`
   into place (sorted into its type folder when Moltrex chose the folder), never over an
   existing file. The scheduler records DONE with the final path, forgets the job's cookies and
   login, and announces it.
6. **Pause, quit, crash: one path.** Pause *cancels* the download task (D5). The backend writes
   an exit checkpoint on the way out; resume calls `download()` again with it. Quitting is the
   same cancel. A crash leaves the last periodic checkpoint, and startup requeues RUNNING jobs
   from it.
7. **Failure.** A backend raises `DownloadError(JobError(kind, detail), retryable=...)`. Retryable
   ones retry with capped backoff from the checkpoint; the rest end FAILED with the kind, and
   the UI shows `EXPLAIN[kind]`: a sentence, an action and a fix button. A 401 also announces
   `LoginNeeded`, and `CoreAPI.log_in` retries with the login.

```
QUEUED ──► RUNNING ──► (VERIFYING, Phase 4) ──► DONE
  ▲  │       │  │
  │  └► PAUSED ◄┘  └──► FAILED ──► (retry) ──► QUEUED
  └──────────────────────────────┘
```
The full table is in `core/job.py`; cancel is removal, not a state.

## Where state lives

| What | Where | Durability |
|---|---|---|
| The queue (jobs, states, errors, positions, `backend_state`) | `~/.local/share/moltrex/queue.db`, SQLite WAL + `synchronous=FULL`, 0600 | Survives a crash and a power cut. A newer DB is refused; a corrupted one is moved aside (D20, D28). |
| Settings | `~/.config/moltrex/settings.toml`, 0600 | Atomic writes; comments and unknown keys kept; a broken file is moved aside, never overwritten (D19). |
| Downloaded bytes | `<folder>/<name>.<job-id[:8]>.part`, then the final name | fsync before every checkpoint and before the move. |
| Resume point | `Job.backend_state`, opaque to the core (HTTP: `checkpoint.py`) | Written with the job; holds no cookies, credentials or URL. |
| Cookies, site logins | Scheduler memory, per job | Never written to disk; wiped on DONE and on removal (golden rule 4). D56 (Phase 3) moves a download's browser cookies into their own 0600 table in the queue, deleted with the job. |
| Remembered site logins | The Secret Service keyring (KWallet, GNOME Keyring), one entry per site | Only when the user ticks "Remember for this site"; a refused one is deleted (D52). |
| The window's size | `~/.local/state/moltrex/window.json` | State, not a setting; a broken file means the default size. |
| Translations | `translations/moltrex.ts` (the template, every source string) and `src/moltrex/ui/i18n/*.qm` (built per language) | A test fails when the template is out of date (D54). |
| Logs | `~/.local/state/moltrex/log/`, 0600 in 0700 | Scrubbed by `redact.py` at the formatter, tracebacks included. |

## Cross-cutting rules, and where they're enforced

| Rule | Enforced by |
|---|---|
| Backend-agnostic core (1) | import-linter contracts; `tests/contract.py`, the suite every backend must pass |
| UI only through CoreAPI (2) | import-linter; `CoreRunner` as the only cross-thread door |
| Never lose a download (3) | the persist→announce order (`_commit`); fsync-then-checkpoint; real kill -9 tests in `tests/integration/test_crash_safety.py` |
| Secrets stay secret (4) | `redact.py` at the log formatter; per-download cookie jars; credentials and logins bound to one origin; tests that grep logs, events and stored rows for secrets |
| Untrusted input boxed (5) | `filenames.sanitise` on every name; collision-safe moves |
| Plain language (6) | `failures.EXPLAIN`, the only place user-facing error words live; every word through `tr()`, checked by a pseudo-translation of the real window (`tests/ui/test_translated.py`, D54) |
| Platform code in `platform/` (8) | import-linter; the Windows CI job |

## Tests

| Where | What |
|---|---|
| `tests/core/` | Pure logic with fakes (`tests/fakes.py`: `FakeClock`, `FakeDownloader`, `MemoryJobStore`, `RecordingEvents`). Fast, no network. |
| `tests/backends/http/` | The engine's pure parts: naming, auth parsing, error mapping. |
| `tests/store/`, `tests/platform/` | SQLite, settings file, disks, the instance lock. Some are `@pytest.mark.linux`. |
| `tests/ipc/` | The socket's wire format and messages (portable, fuzzed), the browser protocol's document, schema and parser kept in step (`test_protocol_doc.py`), and the server's plain connections and browser sessions against good, bad and silent clients (Linux). `tests/test_nmhost.py` drives the host stub over real pipes, and the real console script as a browser runs it. |
| `tests/ui/` | The view models, bridge and controller with pytest-qt, the theme's promises (every text colour WCAG AA in both themes), our QML components in a real engine, and the real window against the real core. `test_smoke.py` is Phase 2's Done-when (add, pause, resume, finish through the window with the real HTTP engine); `test_translated.py` fails on any word that skipped `tr()`; `test_performance.py` runs `tests/perf_probe.py` (frame times with 200 queued + 10 downloading, memory waiting in the tray). Qt draws offscreen (`QT_QPA_PLATFORM=offscreen`, set in `conftest.py`), so no window pops up and CI needs no display; `QT_QPA_PLATFORM=wayland` runs the same tests and the probe on a real desktop. |
| `tests/integration/` | The real engine against `server.py`, a misbehaving local HTTP server on fake `*.test` hosts (`FakeDns`): throttling, drops, lying lengths, redirects, auth, proxies. `test_http_engine.py` is Phase 1's Done-when test, driven only through `CoreAPI`. |
| `tests/browser/` | The rules in both forms (portable), and the browser side with the real core, settings file and socket: two "browsers" connected, a change answered to one and pushed to the other, the popup's status (Linux). |
| `tests/contract.py` | The `Downloader` contract suite; each backend's tests run it. |
| `extension/test/` | vitest: the extension's bridge against a fake port and clock (hello first, replies in any order, the line dropping, the five quiet minutes), the catcher against fake browser APIs, the rule cases shared with the app (`docs/protocol-rules-cases.json`), and both builds' manifests, ids and permissions. `scripts/e2e_catch.py` runs the whole path in real Chrome and Firefox by hand. `npm test` also runs Firefox's linter on the build; `scripts/check.sh` runs it. |
| `tests/test_translations.py`, `tests/test_project.py` | The translation template is current and well formed (D54); project-wide rules such as SPDX headers and named text encodings. |

Every test gets a throwaway HOME and its own short `XDG_RUNTIME_DIR` (autouse fixtures), so nothing touches the real user's files
or browser profiles. Warnings are errors. Tests that depend on timing are checked by pinning
pytest to one CPU core next to a busy loop, the local stand-in for a slow CI runner.

## Where to start reading

1. `core/job.py`: the `Job` and its states. Everything else moves these around.
2. `core/downloader.py`: the backend contract and "pause = cancel".
3. `core/api.py`, then `core/scheduler.py`: commands in, the persist→announce discipline.
4. `backends/http/engine.py`: the module docstring walks through one download.
5. `app.py`: how it's all wired.
6. `tests/integration/test_http_engine.py`: the whole thing exercised end to end.

## Extending it

- **A new backend** (yt-dlp, gallery-dl, torrent): implement `Downloader` in
  `backends/<name>/`, keep everything it needs to resume in `events.checkpoint(...)`, map
  failures to an `ErrorKind`, run `tests/contract.py` against it, and register it in
  `app.default_backends`. Share the app's `HostLimiter` so the per-site cap stays global. The
  `SpeedLimiter` is owned by the HTTP engine for now; the second backend moves it into the app
  wiring, shared the same way (D34).
  Never import another backend, and never add `if backend == ...` outside `backends/`.
- **A new error**: add an `ErrorKind` (never reuse or rename a stored value) and its `EXPLAIN`
  entry; a test fails if any kind lacks one.
- **A new setting**: declare it in `core/settings.py` with its default, rule and help text; the
  file format, validation and first-run comments follow from that.
- **A schema change**: append a migration in `store/sqlite.py`; never edit an old one.
