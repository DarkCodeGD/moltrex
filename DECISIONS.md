# Moltrex Decision Log

Why things are the way they are. Add new decisions at the bottom; if one is reversed, mark it
**Superseded by Dn** and link the new entry. Don't re-argue a decision here without new
information.

Each entry has a status: **Proposed** (drafted, not yet confirmed by the owner: may still
change), **Accepted** (settled: later sessions build on it), or **Superseded by Dn**.

---

### D1 — Python 3.12+ and PySide6 (2026-11-28, Accepted)

The app is written in Python 3.12+ with PySide6 (Qt 6). **Why:** this is the owner's choice for a
cross-platform toolkit that keeps Windows possible. PySide6 is LGPL, so the license stays flexible.
Python 3.12 brings `tarfile` extraction filters, which auto-extract relies on. Rejected
alternatives: GTK (Linux-first, and Windows support is painful) and Electron (heavy for a
background app that is always running). The Phase 0 torrent spike may raise the minimum Python
version. *Amended by D17: pinned to Python 3.13.* Rust with Tauri 2 was also weighed: a ~20 MB single binary and low idle memory, against
a weaker GUI story, librqbit instead of libtorrent and slower iteration. The owner chose to stay
on Python (2026-11-28). Don't reopen this without new information, such as package size or
memory turning into a real user complaint.

### D2 — One process, core on its own asyncio thread, `CoreAPI` boundary (2026-11-28, Accepted)

The Qt UI runs on the main thread. The core (scheduler, backends, store) runs an asyncio loop on a
dedicated thread. The UI talks to it only through `CoreAPI`: commands are thread-safe calls that
return futures, and events reach the UI as Qt signals, throttled. The IPC server for the browser
lives in the core. **Why:** a separate daemon (`moltrexd`) would add crash isolation, but it would
also add a second lifecycle, a service install and a UI ↔ daemon protocol before any of it is
needed. Keeping a strict `CoreAPI` boundary means a later split into a daemon only swaps the
transport. Rejected for now: a separate daemon process, and qasync on one thread (a slow disk
write or hash would freeze the UI).

### D3 — SQLite (WAL) for the queue, with versioned migrations (2026-11-28, Accepted)

**Why:** this is the crash safety the "queue survives restarts and crashes" promise needs: atomic
writes and no partial JSON files, and it's in the stdlib. Migrations exist from the first schema
because a user's queue must survive upgrades. Rejected: JSON or pickle files (torn writes on a
crash) and an ORM (unneeded weight for about five tables).

### D4 — aiohttp for the HTTP engine (2026-11-28, Accepted)

**Why:** it's mature and fast at streaming large bodies, gives fine control over connections and
timeouts, and the same library serves as the fault-injection test server. Rejected: httpx (HTTP/2
is nice, but streaming throughput is lower and 1.0 has been in limbo for a long time), pycurl
(fast, but awkward async and harder to package), and requests (sync only).

### D5 — The `Downloader` interface is the only thing the core knows (2026-11-28, Accepted)

Each backend implements `start / pause / resume / cancel`, declares `capabilities` (resumable,
multi-connection, known size, has sub-items), emits `Progress` / `StateChanged` / `Failed(ErrorKind)`
events, and keeps its private data in an opaque `backend_state` blob that the store saves without
reading it. **Why:** this is the owner's "backend-agnostic core" principle turned into a contract.
It lets HTTP, yt-dlp, gallery-dl and libtorrent share one queue, one UI and one plugin pipeline.
Enforced by import-linter (golden rule 1).

### D6 — The browser reaches the app through a native-messaging stub and a local socket (2026-11-28, Accepted)

The browser launches `moltrex-nmhost` (a tiny Python entry point). It validates each message
against the schema and forwards it over a 0700 Unix socket in `$XDG_RUNTIME_DIR` to the running
app, starting the app if it isn't running. **Why:** browsers start a fresh host process per
connection, so the host can't be the app itself. Native messaging is the only channel that
doesn't open a network port. Firefox Snap supports it in the stable channel, and Firefox Flatpak is
gaining it through xdg-native-messaging-proxy (Firefox 157, experimental). Chromium Flatpaks have
no confirmed support. **Pending:** the Phase 0 sandbox spike decides whether a localhost
WebSocket with a pairing token is added as a fallback transport (see Open questions).

### D7 — One TypeScript MV3 extension, two builds (2026-11-28, Accepted)

There is one source tree in `extension/`, built with esbuild into a Firefox build (with
`browser_specific_settings`) and a Chromium build, and webextension-polyfill smooths over API
differences. **Why:** the takeover logic, rules and protocol client must not drift between
browsers. MV3 is required for the Chrome Web Store, and Firefox supports it. Browser-only APIs
(`pageCapture` in Chromium, for example) sit behind small adapters.

### D8 — Third-party engines run as subprocesses; libtorrent runs in-process (2026-11-28, Accepted)

yt-dlp, gallery-dl and ffmpeg run as child processes that report machine-readable progress. **Why:**
crash isolation, pause that works by killing the process, independent updates (yt-dlp breaks
weekly), and a clean license boundary (gallery-dl is GPL-2.0). libtorrent is the exception: it's
a long-lived session with resume data, so it runs in-process through its Python bindings on the
core thread's executor. Rejected: importing yt-dlp as a library (it ties our release cadence to
theirs, and an in-process crash would kill the queue).

### D9 — First-party plugins only, through a hook API (2026-11-28, Accepted)

Plugins live in `moltrex/plugins/`, register lifecycle hooks, and declare a settings schema. They
run inside the app and are trusted. Third-party loading is parked until a permission system exists
(After 1.0). **Why:** this is the owner's principle. A real hook API from the start means the
first-party plugins test the design that third-party plugins will use later.

### D10 — Tooling: uv, ruff, pyright, pytest, import-linter; vitest for the extension (2026-11-28, Accepted)

Check command: `uv run ruff check && uv run pyright && uv run pytest`, plus `npm test` in
`extension/`. **Why:** fast, standard and CI-friendly. import-linter turns golden rules 1, 2 and 8
into failing tests instead of review comments.

### D11 — Integrity runs as a pipeline stage before "done" plugins (2026-11-28, Accepted)

The order is download → verify → organise → done plugins (notify, extract, install). A mismatch
quarantines the file and stops the pipeline. **Why:** auto-extracting or one-click installing a
corrupted or tampered file is the exact harm integrity checking exists to prevent. Labels state
what was checked ("matches the published SHA-256") and never say "safe" (golden rule 7), because a
checksum from the same server proves integrity, not authenticity.

### D12 — Errors are an `ErrorKind` taxonomy with human copy and a suggested action (2026-11-28, Accepted; implemented by D31)

Backends map their failures (HTTP status, socket errors, yt-dlp/gallery-dl exit text, libtorrent
alerts) to a shared `ErrorKind`. The UI renders a sentence and a fix button from a table, and raw
details stay under "Details". **Why:** "friendly errors" is a core promise, and putting it in one
table keeps the wording consistent across backends and translatable later.

### D13 — Distribution: .rpm, .deb and a GitHub install script; no Snap or Flatpak for the app (2026-11-28, Accepted)

Moltrex ships as a .rpm and a .deb built with nfpm, each containing a self-contained venv in
`/opt/moltrex` with pinned wheels, and as an `install.sh` on GitHub Releases that does a
per-user install into `~/.local` without root. Everything comes from GitHub Releases with a
published `SHA256SUMS`. **Why:** the owner's call. They don't want Snap, and Flathub is unlikely to
accept this app. Native installs also make native messaging (no sandbox between the browser and
the host) and PackageKit one-click install simpler. A bundled venv avoids depending on distro
PySide6 versions, which lag on Debian/Ubuntu. **Not doing:** Snap, Flatpak, AppImage for the app
itself, or a hosted dnf/apt repo before 1.0. **Consequences:** the app needs its own update notice
(Phase 10). Snap and Flatpak *browsers* are still supported (Ubuntu's default Firefox is a Snap),
so the Phase 0 sandbox spike stays. Packages are large (the PySide6 wheels alone are a few
hundred MB), which is acceptable for 1.0. Trimming unused Qt modules is a later optimisation.

### D14 — License: GPL-3.0-or-later (2026-11-28, Accepted)

All Moltrex code (app and extensions) is GPL-3.0-or-later, with SPDX headers in source files and
the full text in `LICENSE`. **Why:** the owner's call. It keeps forks and redistributions open,
and it sits comfortably beside the tools Moltrex works with. PySide6 (LGPL-3.0), libtorrent
(BSD-3), aiohttp (Apache-2.0) and yt-dlp (Unlicense) are all GPL-3.0-compatible. gallery-dl
(GPL-2.0) and ffmpeg run as separate processes (D8), so no linking question arises. Rejected:
MIT/Apache-2.0 (more permissive, but it would let closed forks bundle the work). The Phase 10
license audit still checks every bundled wheel and the NOTICE file. AMO and the Chrome Web Store
both accept GPL-3.0 extensions.

### D15 — Windows ships after 1.0 as a `.exe` installer (2026-11-28, target Accepted, tooling Proposed)

**Accepted:** Windows users will install Moltrex from a `.exe` installer. This is the owner's
goal, planned for after the Linux 1.0. **Proposed tooling:** PyInstaller (or Nuitka for a
smaller and faster build) to freeze the app, Inno Setup for the installer, and a named pipe for
IPC. Native-messaging hosts are registered through registry keys instead of JSON files in
profile directories. **Why:** Inno Setup is free, scriptable in CI, and produces the familiar
"Next, Next, Finish" `.exe`. MSIX was rejected because it is sandboxed and awkward for native
messaging. **Consequences now:** the headless core tests run on Windows CI from Phase 0, so the
port stays cheap. **Watch out:** an unsigned `.exe` triggers a SmartScreen warning that scares
average users. Budget for code signing (Azure Trusted Signing or an OV certificate) before the
Windows release.

### D16 — Fedora KDE Plasma (Wayland) is the primary target; GNOME comes later (2026-11-28, Accepted)

Moltrex is built and verified first on the owner's setup, Fedora KDE Plasma on Wayland. Every
phase's "Done when" is checked there. GNOME support (it has no system tray by default, and its
notifications behave differently) and full test passes on Fedora Workstation and Ubuntu are
Phase 10 work. **Why:** the owner's call. Getting one real machine working properly beats
spreading effort thin. KDE also suits a Qt app: the tray (StatusNotifierItem), notifications and
KWallet (through Secret Service) all work out of the box. **Consequences:** Linux-specific code
stays behind `platform/` (golden rule 8), so adding GNOME means writing small adapters, not
rework. Wayland limits some tricks, such as reading the clipboard in the background and
positioning windows, so features are designed with that in mind from the start.

### D17 — Python is pinned to 3.13, and the app ships its own interpreter (2026-11-28, Accepted)

`requires-python = ">=3.13,<3.14"` and `.python-version` = 3.13. The .rpm/.deb and `install.sh`
bundle a uv-managed CPython 3.13 with the venv instead of using the system Python. **Why:** the
Phase 0 torrent spike found libtorrent 2.1.3 wheels only for cp39–cp313. Fedora 44's system
Python is 3.14, so relying on the system interpreter would break torrents (Phase 8) on the
owner's own machine. 3.13 still has the `tarfile` filters that D1 needed. **Revisit** when
libtorrent publishes cp314 wheels: raising the pin is a one-line change plus a test run.
Rejected: Fedora's `python3-libtorrent` RPM (it ties us to the system Python and to
distro-specific packages, which conflicts with D13's bundled venv).

### D18 — Browser spike results: native messaging works on .rpm browsers; Flatpak fallback deferred (2026-11-28, Accepted)

Fills D6's "Pending". The spike (`spikes/native-messaging/`) passed a full round trip, extension →
host stub → Unix socket → app → reply, on **Firefox 161 and Brave 1.100 (.rpm), Fedora 44 KDE**.
So D6's design stands with no localhost fallback for now. Facts the Phase 3 installer must respect:
1. **Firefox reads `~/.mozilla/native-messaging-hosts` even on the XDG layout** (Mozilla bug
   2005167). `~/.config/mozilla/native-messaging-hosts` is ignored. Creating
   `~/.mozilla/native-messaging-hosts` does not move the profile (tested on a throwaway HOME).
   Never create `~/.mozilla/firefox`. System-wide installs (.rpm/.deb) use
   `/usr/lib64/mozilla/native-messaging-hosts` and `/usr/lib/mozilla/native-messaging-hosts`
   instead.
2. **Each Chromium browser reads a fixed `~/.config/<vendor>/NativeMessagingHosts`**, not its
   `--user-data-dir`, so every browser needs its own manifest copy. *(Google Chrome reads it from its profile folder instead:
   see D62.)*
3. **A stable extension ID** comes from a pinned manifest `key` (Chromium) and the Gecko `id`
   (Firefox). The real key pair is generated in Phase 3, and the private key never goes in git.
4. **One MV3 manifest serves both browsers** (`background.service_worker` + `background.scripts`).
**Deferred:** Snap browsers (not on Fedora) and Flatpak browsers (none installed) are tested in
Phase 10 alongside GNOME/Ubuntu (D16), using the same headless runner. The localhost fallback
transport is decided then.

### D19 — Settings: a typed model saved to `~/.config/moltrex/settings.toml` (2026-11-28, Accepted)

All user settings (download folder, limits, connections, speed limit, organise rules, proxy, plus
the deep Advanced options) live in one typed model with defaults, validation and a
`schema_version`. It's saved atomically (write a temp file, fsync, rename) to
`$XDG_CONFIG_HOME/moltrex/settings.toml` with **tomlkit** (*amended 2026-11-28 while building it:
originally tomllib + tomli-w, but tomli-w drops every comment on save, which would wipe a power
user's notes; tomlkit round-trips comments, key order and unknown keys*).
Unknown keys are kept on save, and bad values fall back to their default with a logged warning.
The UI, the IPC server and the plugins change settings only through `CoreAPI`. **Why:** the
Phase 0 gate found settings had no home, even though Phase 1 needs them and the owner wants
qBittorrent-level options. A hand-editable file in the XDG config dir is what power users expect,
it survives a reset or deletion of the queue DB, and keeping it apart from the queue (D3) means a
corrupted database never takes the settings with it. Rejected: a settings table in SQLite (atomic,
but opaque to users and tied to the queue DB) and QSettings (Qt-only, while the core must stay
Qt-free under golden rule 2).

### D20 — Queue durability: SQLite WAL + `synchronous=FULL`, 0600, corruption quarantined (2026-11-28, Accepted; refined by D28)

`~/.local/share/moltrex/queue.db` uses WAL with `synchronous=FULL`: every commit is fsynced, so
a committed change survives an app crash *and* a power cut. Schema changes are append-only
migrations tracked in `PRAGMA user_version`, one transaction each. A newer database raises
`StoreTooNewError` and is never touched. An unreadable database is moved aside
(`queue.db.broken-<time>` plus its -wal/-shm) and a fresh queue starts. Files are created 0600 in
a 0700 folder. **Why:** golden rule 3 (never lose a download), plus queued URLs can carry signed
tokens. `NORMAL` would be faster, but in WAL mode it can lose the last commits on power loss,
such as a just-added job. FULL's extra cost is one fsync per commit, and progress checkpoints
happen only every few seconds per job, so that's a handful per second. **Watch:** measure the
commit rate under 10 active downloads in Round D (crash safety). If fsyncs ever show up in
profiles, batch checkpoints into one transaction rather than weakening durability.

### D21 — Scheduler concurrency: memory → write → announce, two tasks per job, no preemption (2026-11-28, Accepted)

Everything in the scheduler runs on the core's asyncio loop, with no locks. Every change follows
one order: update the in-memory job synchronously, queue its write on the single FIFO store
thread (`StoreWorker`, which queues at call time and is shielded from cancellation), and announce
the event only after the write lands. Each running job has an inner task (the backend download
plus retries), which pause, remove and shutdown cancel, and a supervisor that is never cancelled
and records the outcome. **Why:** golden rule 3 without locks. A lock held across awaits
deadlocks the moment a supervisor needs it, and the synchronous memory change already rules out
acting on stale state. The two-task split settles the pause-versus-finish race in favour of the
real outcome: a file that is complete and renamed into place is DONE, never "paused". Queue
policy: changing the order or lowering `max_simultaneous` never interrupts a running download
(as in browsers and most download managers; qBittorrent-style preemption can be added later
behind a setting). Retryable errors back off 1, 2, 4 … 60 s for `connections.retries` attempts,
each resuming from the latest checkpoint. The per-host cap lives in `HostLimiter`, which every
backend connection acquires. It's a counter plus a Condition rather than one semaphore per host,
so the limit can change live. **Rejected:** a thread per download (the GIL plus locking
everywhere) and one asyncio.Lock around the scheduler (deadlock-prone, as above).

### D22 — CoreAPI shape: async methods on the loop, one generic thread-safe door (2026-11-28, Accepted)

D2 says how the core is built. This entry fixes how it's used. `CoreAPI` methods are all coroutines that
run on the core loop. Other threads call them through `CoreRunner.call(CoreAPI.method, *args)`,
which returns a `concurrent.futures.Future` and is typed with ParamSpec, so every command gets
the same checked door. Calling the door from the core thread raises (code there awaits
directly). Events are delivered by `subscribe()`, which works from any thread; callbacks run on
the core thread. `cancel` means stopping an unfinished download for good, deleting the partial
file and removing the entry. `remove` takes any entry off the list and keeps a finished file.
A settings change is validated all-or-nothing, saved on the store thread, applied, then
announced. The composition root (`app.open_core`) opens SQLite *inside* the core thread.
**Why:** a hand-written thread-safe wrapper per method doubles the surface and drifts out of
sync. Plain coroutines let the IPC server (Phase 3), which lives on the same loop, await them
directly. **Rejected:** Qt signals as the API (that would tie the core to Qt, against golden rule
1) and a synchronous API with locks (D21).

### D23 — HTTP engine: probe-as-first-segment, dynamic splitting, fsync-then-checkpoint (2026-11-28, Accepted)

The first request (`Range: bytes=<first missing byte>-`) is the probe *and* the first segment.
A 206 reply enables multi-connection, a 200 reply falls back to a single connection, and no
request is wasted. Other connections take half of the largest unfetched stretch (≥ 2 ×
`min_split`, aligned to 4 KiB), and a connection that finishes early takes work again. One
`<name>.<job-id>.part` per job is preallocated, and writes go through a 4-thread disk pool,
never the loop. A checkpoint is fsync-then-report: the cursors are snapshotted, the file is
fsynced, then the snapshot is emitted. Checkpoints hold no URL, cookies or credentials, and a
resume always starts from the job's own URL (signed CDN targets expire). A dropped connection
reconnects its segment, writes the bytes it already received first, and only counts as a
failure when it made no progress (3 in a row escalate to the scheduler). Responses are never
decompressed. A finished file never overwrites an existing one (`name (1).ext`). A connection's
host slot moves with a cross-host redirect, releasing before acquiring. Every write is checked
against the response's Content-Range start. **Why:** golden rules 2 and 3. A hand-off of byte
ranges between connections is where download managers corrupt files, so the planner is pure and
property-tested, and the engine double-checks offsets before writing. **Found while building:** an
`await` between starting helper connections and claiming segment 0 let a helper take it, and the
probe wrote byte 0 onward into a split piece; the guard now catches any recurrence. **Rejected:**
fixed N equal segments (the slowest connection holds up the end), threads per connection (GIL,
locking), and writing on the loop (a slow USB stick freezes everything).

### D24 — Redirects are followed by hand; cookies are scoped and memory-only (2026-11-28, Accepted; "memory-only" superseded by D56)

Every request goes through `backends/http/redirects.py`, which follows redirects one hop at a
time (at most 20, http(s) only) and decides per hop what the hop may see. **Cookies:** the
browser's cookies (`BrowserCookie`: name, value, domain, path, secure, host_only) are seeded
into a per-download aiohttp jar with each one pinned to its host or domain. A cookie given
without a domain would otherwise be filed as "shared" and sent to every host. Cookies set during
the chain go into the same jar, and a raw `Cookie:` header from the browser is never forwarded.
**Credentials** (`Authorization`, `X-Api-Key`, … the redaction list) and `user:pass@` in the URL
are bound to the first origin (scheme + host + port). **Referer** follows
`strict-origin-when-cross-origin`. Cookies live in the scheduler's memory per job (passed in
`CoreAPI.add(cookies=)`, carried on `DownloadTask.cookies`, `repr` hides the value), and are
dropped when the job finishes or is removed, but kept across retries and manual resumes. They
never reach the Job, the store, a checkpoint or a log. **Why:** golden rule 4. A GitHub release
link sends your session to a CDN, and a careless downloader sends the session cookie and token
along with it. aiohttp's own redirect handling can't strip per-origin credentials. **Trade-off:**
after a restart, a resumed download has no cookies until the browser hands them over again.
Whether to keep them encrypted at rest is the open cookie-storage question (resolve before
Phase 3). **Rejected:** a raw `Cookie:` header (sent to every hop), `allow_redirects=True` plus
stripping (aiohttp re-adds session-level headers), and persisting cookies in the queue database
(a plain-text session store on disk).

### D25 — Proxies: aiohttp for HTTP(S), aiohttp-socks for SOCKS, one pool per route (2026-11-28, Accepted)

`backends/http/proxy.py` turns `proxy.mode`/`proxy.url` into a `Route` (direct, http, socks).
**HTTP(S) proxies** use aiohttp's own proxy support: absolute-URL requests for http targets,
CONNECT for https. Credentials stay in the proxy URL, and aiohttp sends them as
`Proxy-Authorization` on the proxy hop only. `proxy_headers` is ignored by aiohttp for plain-http
targets, and `proxy_auth` is deprecated. **SOCKS** uses aiohttp-socks with curl's meaning:
`socks5h` resolves at the proxy (no local DNS leak), `socks5`/`socks4` resolve locally. **Pools:**
one connector per route, reference-counted by the downloads using it. A proxy change applies to
downloads that start afterwards, and an old pool closes when its last download finishes.
**Errors:** an unreachable proxy is kind `proxy` (retryable). A proxy that says no (SOCKS auth,
CONNECT/plain 407) is kind `proxy_refused` and is not retried. A `Route`'s repr and label hide
the password. **`system` mode** calls an injected `system_proxy()`, which Phase 2 wires to KDE's
setting and then `*_proxy`. `trust_env` stays off, so no proxy applies without being chosen.
**Why:** users behind work and school proxies, and privacy users on Tor/SOCKS, would otherwise
get downloads that silently bypass or fail. **Rejected:** tunnelling everything through
CONNECT (squid allows CONNECT only to 443 by default, so plain-http downloads break), rebuilding
one shared connector on change (kills running downloads), and `trust_env=True` (also reads
`.netrc` and applies env proxies nobody chose in Moltrex).

### D26 — Resume validation: If-Range on the resumed probe, validators checked on every range (2026-11-28, Accepted)

A resume must never glue two versions of a file together. The resumed probe sends `If-Range`
with the strong ETag, or Last-Modified when there's no strong ETag (RFC 9110 forbids weak
ETags there). A server that sees a change answers 200 with the whole new file. When it also
advertises `Accept-Ranges: bytes`, that 200 means "changed", not "no range support", so the
engine restarts with a fresh probe and the new file gets every connection again. Because many
CDNs ignore If-Range, every resumed and extra-connection 206 is also checked: ETag first (when
both sides have one), Last-Modified only when they don't, then size. A change found on the
probe restarts from zero right away. A change found on an extra connection stops the run as
`changed` (retryable), and the retry's If-Range sends it back to zero. The extra connections
don't send If-Range: their 206's validators show a change anyway, and If-Range would only make
the server send a whole file we'd throw away. **Why:** the classic silent download-manager bug.
A site ships a same-size new build between pause and resume, and the user gets a file that's
half of each. **Trade-off:** servers behind load balancers with per-node ETags (inode-based
Apache ETags) make every resume restart from zero. That's correct but slow, and Firefox and
Chrome behave the same way. **Limit:** a same-size swap on a server with no validators at all
goes unnoticed. Phase 4's hash checks are the backstop.

### D27 — A job's folder is pinned when it first starts; crash safety is proven with real kill -9 (2026-11-28, Accepted)

`Job.target_dir` used to stay empty until the job finished, so every (re)start asked the
current download-folder setting. If the folder changed between a pause or crash and the resume,
the engine looked for the `.part` in the new folder, didn't find it, started over and stranded
the half-download in the old one. The scheduler now pins the folder in the same store write
that marks the job RUNNING. A job that never started still follows the setting. (Round E's
auto-organise picks the *final* folder for the finished file and keeps the `.part` where it
started.) **Proof:** `tests/integration/crash_child.py` runs the real composition root
(`app.open_core`: SQLite queue, core thread, scheduler, HTTP engine) in its own process. The
only test knobs are FakeDns and a 0.2 s checkpoint interval. The test reads the queue file
read-only from outside until a checkpoint lands, kills the process (SIGKILL, or
TerminateProcess on Windows), checks that every byte the surviving checkpoint claims really is
in the `.part`, then starts a second process that must resume (If-Range, no fresh start) to a
byte-identical file. A kill can't show a missing fsync, since the page cache survives it, so a
spy test pins the ordering instead: every checkpoint comes right after an fsync of the
`.part`. **Found while building:** the folder-pinning bug above, which only a cross-process
test exposed.

### D28 — Only real corruption moves the queue aside; a bad moment is retried, then refused (2026-11-28, Accepted)

Refines D20. `SqliteJobStore.open` caught `sqlite3.DatabaseError` and quarantined the file, but
`OperationalError` is a subclass of it. "Database is locked", "disk I/O error" and "unable to
open" therefore all counted as corruption: the user's whole queue was moved aside and Moltrex
started empty. Windows CI showed one real trigger: a restart right after a crash, while Windows
still holds the dead process's file locks. Others are a second Moltrex instance or a
permissions slip. Now only `SQLITE_CORRUPT`/`SQLITE_NOTADB` (extended codes masked to their
primary code) or a failed `quick_check` quarantine the file. Anything else is retried four
times over about 2 s, then raised as `StoreUnavailableError` ("Is Moltrex already running?
The queue was left untouched."), and `app.run` exits with that message. **Why:** golden rule
1, the queue is the user's data. A false "corrupted" verdict destroys it, while a false
"busy" verdict costs one restart. **Rejected:** a longer retry (a running second instance
would make every start hang, and Phase 2's single-instance handling is the real answer to
that).

### D29 — File names: one trust order, portable sanitising everywhere, a move that never overwrites (2026-11-28, Accepted)

A download's name comes from, in order: the user's or browser's choice, the server's
Content-Disposition (`filename*` per RFC 5987 beats `filename`, per RFC 6266), the last segment
of the final URL, then "download". If that name has no extension, the Content-Type adds one,
using the standard library's built-in MIME table only, so names don't depend on what's installed
in `/etc/mime.types`. Common rule-breaking is read the way browsers read it: raw UTF-8,
%-encoded plain names, RFC 2047 words and unquoted names with spaces.
Every name, including the user's, goes through `core.filenames.sanitise`. It uses the
**strictest common rules on every OS**: no `<>:"/\|?*` or control characters, no leading dots
(hidden files), no trailing dots or spaces, Windows' reserved names prefixed with `_`, invisible
bidi and zero-width characters removed (the `invoice‮fdp.exe` trick), NFC, and at most 240 UTF-8
**bytes** (ext4's limit is 255 bytes, minus the `.part` suffix). It is idempotent, which a
seeded fuzz checks, because a resumed job re-sanitises its stored name and must land on the
same file. Extensions are split smartly: `.tar.gz` stays whole, and `v1.2.3.zip` collides into
`v1.2.3 (1).zip`. The finished `.part` is moved with a hard link, which fails atomically if the
name is taken, then the `.part` name is unlinked. Filesystems without hard links fall back to
check-then-rename, and Windows renames never replace. **Why:** names come from strangers, and
golden rule 3 says never lose a file. A name that's legal on ext4 but not on the FAT32/exFAT
USB stick the user copies it to fails later, with no clue why (Firefox sanitises the same way
for the same reason). The old exists-then-replace could let two downloads finishing with one
name silently replace each other. **Rejected:** per-OS rules (simpler, but they break on
removable drives); `renameat2(RENAME_NOREPLACE)` through ctypes (Linux-only, and not on every
filesystem). **Accepted risk:** a crash between the link and the unlink leaves the finished file
plus its `.part`, and the resume then finishes it a second time as `name (1)`. That's a
duplicate, never a loss.

### D30 — Auto-organise sorts at the finish line, and only folders Moltrex chose (2026-11-28, Accepted)

When `downloads.organise` is on (the default), a finished file goes into a per-type subfolder
of the download folder: Videos, Music, Pictures, Documents, Archives, Programs, Disk images,
Models, or Other for anything unlisted. The extension lists are settings (`[organise]` in
settings.toml, one space-separated list per folder, read forgivingly). An extension listed
twice goes to the first folder that lists it. A double extension is matched whole first
(`tar.gz`), then by its last part. The folder names are fixed until the UI is translated.
`.bin` is deliberately unlisted, since it could be firmware, model weights or game data.
**Sorting happens in the backend's final move, not at the start.** The `.part` lives in the
pinned download folder (D27), and the finished file is linked straight into
`<folder>/<Type>/` with the same no-overwrite guarantee as D29. **Why:** a file's type is only
certain once it has its final name, which a paste-a-URL download learns from the server's reply.
Sorting at add time would guess wrong for `?id=5` links. A same-filesystem rename is instant
and atomic, and the core never touches files.
A new persisted job field, `organise` (schema 2), records "Moltrex chose this folder". It is set
in the same write that pins the folder, so a kill -9 mid-download still sorts the file, and the
crash tests prove it. It is cleared when the job finishes. A folder the user picked for one
download is never reorganised. The setting is read when the task is built, so switching it off
also covers queued and paused downloads. **Sorting must never fail a finished download:** if
the type folder can't be created (a file has that name), can't be written to, or is on another
drive (a symlink to a second disk), the file stays in the download folder and a warning is
logged. Every backend must honour `DownloadTask.organise`, and the Downloader contract suite
checks it. **Rejected:** a separate core step that moves the file after the backend finishes
(a second move, another crash window, and file I/O in the core); sorting at add time from the
URL. **Later, if users ask:** copying across drives, and renaming folders in the UI.

### D31 — The error table: a kind and raw facts in, the words and a `Fix` out (2026-11-28, Accepted)

Implements D12. `core/failures.py` holds `ErrorKind`, 23 kinds covering the network, the
server's answer, the disk and Moltrex itself, plus one `EXPLAIN` table that gives each kind a
plain `message` (what happened), an `action` (what to do) and a `Fix`, the one button the UI
offers (retry, restart, open in browser, enter password, choose folder, proxy settings,
report bug). A `JobError` is now just `kind` + `detail`, and `message`, `action` and `fix` are
read from the table. A backend **can't** word an error its own way: it only picks the kind and
keeps the raw facts ("HTTP 403 Forbidden", "ECONNRESET") for "Details". Tests check that the
table covers every kind, that every sentence is plain (capitalised, ends with a full stop,
≤ 120 characters, with no status codes, errno names or jargon; golden rule 6), and that the
stored values never change. The queue stores only the kind and the detail, so an old failed
job shows today's wording. An unknown stored kind degrades instead of failing: `http_*`
becomes `HTTP_OTHER`, anything else `INTERNAL`. That covers first-cut values such as
`http_400`, so a queue never fails to load over a kind. Mapping: 401 → enter a password
(Round E's HTTP auth item raises the event), 403 → sign in or a stale link, 407 → proxy
refused, `ENOSPC`/`EDQUOT` → disk full, `EFBIG` → too big for the drive (FAT32). **Why:**
one table keeps the wording consistent across yt-dlp, gallery-dl and torrents later, makes
translation a single-file job, and gives the Phase 2 UI a button for every failure without
string matching. **Rejected:** keeping per-site messages next to the kind, because they drift
apart and can't be translated in one place.

### D32 — Room on the drive: checked before the first byte, then really reserved (2026-11-28, Accepted)

When the size is known, the engine checks two things on the disk pool before the `.part`
exists: the drive's per-file limit (only FAT has one worth checking: a file over 4 GiB to a
FAT32 stick fails as `TOO_BIG_FOR_DRIVE`), and free space (size + 64 MiB spare, so a drive is
never filled to its last byte, which some programs and btrfs cope badly with). Both fail
**before downloading, not retryable**, with the numbers kept in the detail. Then the space is
**really reserved** with Linux `fallocate(2)` (mode 0, called through ctypes). It's instant on
ext4, btrfs, XFS and tmpfs. Before this, `truncate()` made a sparse file that reserved
nothing, so three downloads that each fit could together fill the drive and fail at 80%. Now the
kernel does that bookkeeping. Where `fallocate` isn't supported (some FAT/FUSE drives, ZFS), the
file stays sparse, and a full drive surfaces as `DISK_FULL` when a write fails (D31). An
unknown size is never refused up front. Filesystem types come from `/proc/self/mountinfo` (the
deepest, latest mount holding the path) on Linux and `GetVolumeInformationW` on Windows, in
`platform/disks.py` (golden rule 8). **Rejected:** glibc's `posix_fallocate`, which on
filesystems without fallocate silently writes every block (minutes for a big file on a USB
stick); a reservation table inside the engine (it duplicates what the kernel does exactly, and
misses other programs). **For the Windows port (D15):** `truncate()` on NTFS allocates, but
writing far past the "valid data length" makes Windows zero-fill the gap synchronously, which
hurts multi-connection downloads that write near the end first. Revisit with sparse files or
`SetFileValidData` when Windows ships.

### D33 — Site logins: a 401 asks the user; Digest preferred, Basic only on request, one site only (2026-11-28, Accepted)

A 401 becomes a `LoginRequiredError`, carrying the site (origin), the server's realm (untrusted
text) and whether the login we sent was refused. The job fails as `NEEDS_PASSWORD`, and right
after that FAILED state is on disk, the core announces **`LoginNeeded(job_id, site, realm,
rejected)`**. The Phase 2 UI shows its prompt from that event and answers with
**`CoreAPI.log_in(job_id, username, password)`**, which requeues the job. The login is a
`SiteLogin` bound to the site that asked. It lives in the scheduler's memory per job (like the
browser's cookies, D24), rides on `DownloadTask.login`, is dropped when the job finishes or is
removed, and never reaches the Job, the store, a checkpoint, an event or a log; `repr` hides
both the name and the password. Tests check log text, events and stored rows for the password.
In the engine, one `LoginMiddleware` per download answers challenges, attached per hop **only
to the login's own origin**. It uses aiohttp's `DigestAuthMiddleware` whenever Digest is
offered, so the password never crosses the wire. It uses **Basic only when the server offers
Basic and not Digest**: Basic is never sent up front, and a refused Digest never falls back to
it. After the first challenge, the other connections answer up front, so a download pays for
one 401, not one per connection. `https://user:pass@host` URLs keep working as before (D24).
**Why:** golden rule 4, plus the shipping line's "links that need a login". Asking only when
asked means a password is never offered to a site that didn't request it, and Digest-first
means a site that supports it never sees the password. **Trade-off:** after a restart, a
resumed download asks again, because nothing is saved. Remembering logins (in the system
keyring, never the queue) is a later feature if users want it. **Not covered:** NTLM,
Negotiate and Bearer challenges (rare for downloads; they show as `NEEDS_PASSWORD`, and the
detail lists what the site offers).

### D34 — The total speed limit: a shared token bucket that may go into debt (2026-11-28, Accepted)

`speed.limit_kib_per_s` (0 = unlimited) caps the engine's total download speed across every
download and connection. `SpeedLimiter` lives in `core/limits.py` next to `HostLimiter`. Each
connection calls `take(n)` *after* receiving `n` bytes, and if the bucket goes negative it
sleeps off its share of the debt. Eight connections therefore add up to exactly the limit with
no lock or central queue, and since the waiting connection stops reading, TCP slows the sender
itself: a real network limit, not just a slow writer. An idle download can burst at most 0.25 s
worth. Sleeps run in 100 ms slices and every limit change forgives old debt, so raising or
lifting the limit is felt at once; setting the same value again changes nothing.
`configure()` applies it live, including to running downloads. Measured: 2 downloads × 8
connections at 2 MiB/s total took 1.77 s for 4 MiB (predicted 1.75 s). **Found on the way:**
each connection held up to 1 MiB before its first disk write, so a slow or limited download
showed **no progress for up to a minute**. Buffers are now also flushed after 0.5 s, so slow
downloads write small and often while fast ones still write in 1 MiB batches. **Why:** every
mainstream download manager has a global limit, and adding it later would mean re-plumbing the
read loop. **For now** the engine owns its limiter. When the yt-dlp backend arrives (Phase 5),
one instance is shared through the app wiring, exactly like `HostLimiter`, so the limit stays
global. **Later, if asked:** per-download limits and a schedule ("slow during work hours").
*Update (Phase 1 gate, 2026-11-29): per-download limits moved into Phase 2; the schedule stays
in After 1.0.*

### D35 — One local socket for the app, in `ipc/`, shared by single-instance and the browser bridge (2026-11-29, Accepted)

Phase 2 needs a second launch (`moltrex <url>`) to reach the running app, and Phase 3's
native-messaging stub must reach it too (D6). Both go through **one** local socket: a Unix
socket in `$XDG_RUNTIME_DIR` with 0700 permissions (a named pipe on Windows later, golden rule
8), served from `ipc/` and wired in `app.py`. Its framing and message envelope are designed in
Phase 2 so that Phase 3's `docs/PROTOCOL.md` extends them instead of replacing them. **Why:**
two sockets mean two security surfaces and two protocols to keep compatible. The import
contracts also forbid `ui` from importing `ipc`, so a Qt-only `QLocalServer` in the UI would
either break golden rule 2 or be thrown away in Phase 3. **Alternative rejected:**
`QLocalServer` for single-instance now and a separate socket later. (Owner deferred to this
recommendation at the Phase 1 gate.)

*Built (Round G, 2026-11-29):*
- **Who serves:** whoever holds an exclusive `flock` on `moltrex.lock` in the runtime dir (`msvcrt`
  on Windows). The kernel drops it when the process dies, so a stale lock can't exist. That also
  makes a socket file left by a crash safe to replace. Checking "is the socket there?" instead
  would race when two launches start together.
- **Framing:** a 4-byte little-endian length, then UTF-8 JSON, exactly native messaging's, capped
  at 1 MB both ways and refused before the body is read. Strict decoding: no NaN or Infinity, no
  duplicate keys, an object at the top.
- **Envelope:** `{"v": 1, "type": ...}`. v1 has `ping`, `show` and `open` (≤ 1000 URLs of ≤ 64 KB
  each). Unknown fields are ignored, known ones checked.
- **Errors:** a bad request gets an `error` reply and the connection stays open. A broken frame
  gets one reply, then the server hangs up. Connections idle for 10 s are dropped.
- **The server:** threaded (`socketserver`), off the core's loop, reaching the core only through
  callbacks `app.py` passes in (which use `CoreRunner.call`).
- **Second launch:** retries the socket for up to 5 s, because the first app may still be
  starting.
- **Windows:** the lock works there now; the socket arrives as a named pipe in Phase 3.

*Amended (Round H, 2026-11-29): the focus on Wayland.* A running app may not take the focus on
Wayland by itself: KWin (and Mutter) only flash its taskbar entry. The launcher gives the app it
starts an activation token in `XDG_ACTIVATION_TOKEN`; when that app is the *second* launch, it
passes the token in `show` (`activation_token`, ≤ 256 visible ASCII characters, no `=`: it goes
into the environment, golden rule 5). The running app sets it in its environment only for that
one request, on the Qt thread, right before Main.qml activates the window (Qt's xdg-shell plugin
reads it there), then removes it, so no later activation or child process reuses a spent token.
**Why:** without it "a second launch brings the window to the front" is false on the primary
target. **Alternative rejected:** KDBusService-style D-Bus activation, a second IPC surface next
to D35's socket for the same job. X11 needs no token (KWin's default focus rules allow it).

### D36 — The commit point: once the file has its final name, a cancel can't undo the download (2026-11-29, Accepted)

Amends D5's "pause = cancel". A backend's final move is its **commit point**. A cancel that
arrives while the move is running (the user pressed Pause, or Moltrex is quitting) no longer
raises CancelledError once the move has happened: the backend calls
`downloader.keep_finished_result()`, which undoes every pending cancel of the task (a job can
be paused *and* shut down), and returns the result. The scheduler records DONE whatever the
cancel was for. A Remove at that moment removes the entry and keeps the file, like removing
any finished download. If the move *failed*, the cancel wins as before: the job pauses and its
`.part` is still there. **Why:** raising left the core with a paused job whose `.part` no
longer existed, so resuming started over and saved a second copy as `name (1).ext`. That was
proven at the Phase 1 gate, and every Pause or Quit click could hit it. **Alternative
rejected:** making the whole finish step uncancellable. That would hold up a quit for as long
as a slow drive takes to fsync a large file, when only the rename itself matters.

### D37 — Start over and choose another folder: the partial data is deleted, never moved (2026-11-29, Accepted)

Two `CoreAPI` actions back the error card's `Fix.RESTART` and `Fix.CHOOSE_FOLDER` buttons.
**`restart(job)`** stops the job if it's running, deletes its partial data through the
backend's `discard()`, and queues it again from byte 0. **`change_folder(job, folder)`** does
the same, then points the job at `folder`. It needs a full path, and the folder counts as the
user's choice, so the finished file isn't sorted into a type folder (D30). A paused job stays
paused. Both refuse finished downloads; re-downloading a 🔴 file is Phase 4's to decide.
**Why delete, not move:** the usual reason to change folders is a full or unwritable drive.
Moving a multi-gigabyte `.part` to another drive is a slow copy that can fail halfway, and it
would need a new backend operation that every backend implements. Deleting frees the full
drive at once, and the download starts over cleanly where there's room. **Trade-off:** the
bytes already downloaded are fetched again. If users miss that, a later `relocate()` backend
operation can move the `.part` when it's on the same drive (a cheap rename).

### D38 — Busy servers: fewer connections first, the server's Retry-After second (2026-11-29, Accepted)

A 429 ("too many requests") or 503 ("temporarily unavailable") means the server is busy, not
broken. Three layers, from cheapest to slowest:
1. **An extra connection** refused that way bows out and gives its unfetched bytes back. The
   download continues on the connections that got in and opens no more. Many mirrors cap
   connections per client, and before this one refused connection failed the whole download,
   which then retried with 8 connections and was refused again.
2. **The last connection** waits and tries again, like after a dropped connection (up to
   `RECONNECTS`). It waits the reconnect backoff or the server's `Retry-After`, whichever is
   longer, if that is at most 30 s. A capped server may still count our previous request as
   open for a moment. Failing then would cost one of the job's retries at every segment
   boundary, and a long download from a capped mirror could run out of them. (Found while
   stress-testing this decision.)
3. **The scheduler** takes over when the server keeps refusing or asks for longer than 30 s.
   `DownloadError.retry_after` carries the server's wish. The scheduler waits at least that
   long, never less than its own backoff and never more than an hour, and announces each
   retry as `JobRetrying(job_id, error, wait, attempt)`, a live event like `JobProgress`,
   not persisted. The UI can then say "The server asked Moltrex to slow down. Trying again in
   2 min".
`Retry-After` is read as seconds or an HTTP date; anything else, including non-ASCII digits,
is ignored. **Why:** hammering a server that asked us to wait is how users get rate-limited or
banned, and mainstream download managers degrade to fewer connections rather than fail.

### D39 — Per-download speed limits: a second bucket per job, saved with the job (2026-11-29, Accepted)

`Job.speed_limit` (KiB/s, 0 = none) is that download's own limit, on top of the total one
(D34). It's saved with the job (schema 3), so it survives a restart. Each run gets a
`SpeedLimiter` at that rate, handed to the backend as `DownloadTask.speed`. The backend pays
into it after each read, just as it pays into the global bucket, so the stricter of the two
wins. `CoreAPI.set_speed_limit(job, kib_per_s)` saves the new limit and sets the running
download's limiter, which is felt within 100 ms (D34's slices). Finished downloads refuse it.
**Why:** qBittorrent, IDM and FDM all have per-download limits ("let this big ISO crawl while I
browse"), and the owner likes those options (Phase 1 gate). D34's bucket made it cheap: no new
mechanism, just a second instance per job. **Alternative rejected:** limiting by giving the
job fewer connections. That's coarse, it doesn't hold on a single fast connection, and it
mixes two settings users see as separate.

### D40 — Qt Quick (QML) for the UI, with our own components and thin QML (2026-11-29, Accepted)

The desktop app is Qt Quick through PySide6, not Qt Widgets. It uses its own small component set
(`ui/qml/`), not KDE's Kirigami.
- **QML stays thin:** layout, looks and motion only.
- **Python view models do the work:** `QObject`s and `QAbstractListModel`s in `ui/` hold the
  state and turn user actions into `CoreAPI` calls, and they're tested with pytest like
  everything else.
- **Core events reach Qt through one bridge:** it moves them onto the Qt thread and coalesces
  progress to about 5 updates per second (golden rule 2).
- **Animations live only in the UI:** the core never sends extra events for them.

**Why:** the owner wants a look that is unique to Moltrex, plus smooth animation everywhere
(design pass). Qt Quick draws on the GPU, builds animation in (`Behavior`, transitions), makes a
custom look its natural mode, and only creates visible list rows, so long queues scroll smoothly.
Plasma and KDE's modern apps are built with it, so it fits the primary target (D16).
**Alternatives rejected:**
- *Qt Widgets*: a native look the custom theme would fight; stylesheets can't animate, so every
  transition would be hand-written paint code.
- *Kirigami*: not installable from pip with PySide6, and it would make Moltrex look like every
  other KDE app.

**Cost accepted:** two languages, and somewhat more memory at startup. The owner chose this over
a measurement spike.

### D41 — The visual design: "Obsidian & Ember", a three-panel window, one motion rhythm (2026-11-29, Accepted)

`docs/DESIGN.md` is the spec.
- **Window:** sidebar | speed graph + list | inspector. Both side panels are full height.
- **Themes:** dark "Obsidian & Ember" (the default) and a neutral light "Ash". The app follows
  the system setting, which Settings can override.
- **Accent:** ember orange, used for activity only. Crimson is for errors only.
- **States:** molten / cooled / gold / crimson, each also with a word and an icon.
- **Type:** Space Grotesk and Inter.
- **Motion:** 120/220/320 ms with one ease-out curve, scaled by the desktop's animation setting.
  Performance rules: delegates, one clock, nothing animates while hidden.

**Why:** the name is "molten". The owner picked this direction from a reference image and
approved it from interactive mockups: of three layouts they chose a mix (A's sidebar with C's
graph and inspector), asked for the inspector to be full height, asked for a neutral light
theme, and made smooth motion a must-have. **Alternatives rejected:** the single-column "Flow"
layout (it hides too much in a long queue), and a warm-grey light theme ("looks brownish").

### D42 — "Save to" in the Add dialog: a category is a folder the user chose (2026-11-29, Accepted)

The Add dialog offers the download folder sorted by type (the default), one category's folder,
or any folder. `CoreAPI.add(category="videos")` resolves the category to its folder inside the
download folder **when the download is added**, and treats it like a folder the user picked:
`organise` is off, so a .zip saved to Videos stays in Videos (D30's rule: Moltrex only sorts
folders it chose).
- **Links are found in Python** (`ui/links.py`), from any pasted text: any `scheme://host` but
  `file://`, plus `magnet:`, each once and exactly as written. Whether a backend fetches that
  scheme is the core's answer, not the dialog's.
- **A drop opens the dialog** with the links in and Add focused, rather than adding at once:
  one Enter more, and the drop gets the same "Save to" choice as a paste.

**Why:** a category is a shortcut to a folder; the core already knows the download folder (and
its system fallback), so it resolves the name instead of the UI repeating that rule. Pinning at
add time means the user sees, before adding, the exact folder the file will land in.
**Alternatives rejected:** saving the category on the job and resolving it at the start (a
schema change, and the folder could move under a queued job without the user seeing it);
matching only http(s) links in the dialog (the torrent and video backends add their own
schemes later, and the dialog would have to learn each one).

### D43 — History: finished downloads are the history; files only ever go to the Trash (2026-11-29, Accepted)

The "Finished" view is the history (it was already persisted in the queue; there's no second
store). "Clear history" takes every finished entry off the list in **one** store write
(`JobStore.delete_many`, one fsync for any number). Throwing files away is opt-in, and always
means the system Trash, never deletion:
- **`CoreAPI.remove(trash_file=True)` and `clear_finished(trash_files=True)`** move only a
  *finished* download's own file (`target_dir/filename`). An unfinished download never trashes
  what sits at its future name (that could be someone else's file); a folder in its place, or
  a file already gone, is skipped. A file the Trash refuses keeps its entry, and `TrashError`
  says how many.
- **The Trash is passed in** (`CoreAPI.open(trash=...)`, golden rules 1 and 8):
  `platform/trash.py` uses Qt's `QFile.moveToTrash`, which follows the freedesktop.org Trash
  spec on Linux (restorable from Dolphin or Files) and uses the Recycle Bin on Windows. It's
  imported only when the app serves, so a forwarding launch still never loads Qt.
- **Categories** in the sidebar are D30's kinds of file, decided by the file's name with the
  user's own organise lists, so a filter means the same thing as the folder it would sort into.

**Why:** "Delete the file too" is the one action in Moltrex that can lose something the user
can't download again (a link may have expired). The Trash makes it undoable at no cost, and
asking twice (or an explicit tick) keeps it deliberate. One write keeps clearing hundreds of
entries instant with `synchronous=FULL` (D20). **Alternatives rejected:** permanent deletion
(irreversible, for no benefit); our own Trash implementation (the spec's per-drive rules are
subtle, and Qt already does it right); a separate history table (the finished jobs already
hold everything the history shows).


### D44 — The tray: StatusNotifierItem through Qt.labs.platform; closing asks once; no tray drops (2026-11-29, Accepted)

Moltrex keeps downloading after its window closes, from a tray icon:
- **Qt.labs.platform's `SystemTrayIcon`**, which talks StatusNotifierItem over D-Bus on KDE
  with a plain `QGuiApplication`. `QSystemTrayIcon` would need `QApplication` and all of
  QtWidgets loaded for one icon, against the 150 MB idle target.
- **Closing the window asks once**: "Keep downloading in the background?" with *Keep running in
  the tray* (focused: it never loses a download) or *Quit Moltrex*. The answer is
  `app.close` (`ask` / `tray` / `quit`) in settings.toml. "Quit" quits only after the answer
  is saved, so stopping the core can't lose it. With no tray (`available` false), closing
  always quits and a login start opens the window: Moltrex can never be running with nothing
  on screen to click.
- **Quitting is explicit** (`setQuitOnLastWindowClosed(False)`): the window hiding in the
  tray is not the app ending. Every quit goes through `AppController.quitApp`.
- **`--background`** (what the login entry runs) waits in the tray instead of opening.
- **The tray takes no drops**, a change to the plan: the StatusNotifierItem spec has only
  Activate, SecondaryActivate, ContextMenu and Scroll, nothing for drag and drop. Instead,
  KDE's task manager raises a window when a drag hovers its entry (then the drop lands on the
  window), and the Add dialog picks up a link already on the clipboard when it opens (read
  only at that moment, never watched).

**Why:** a download manager that stops when you close its window loses downloads people
expected to finish. Asking once (instead of silently hiding) means nobody wonders why Moltrex
is still running, and nobody who wanted it gone has to hunt for a Quit. **Alternatives
rejected:** always hide to the tray (surprising, and invisible where no tray exists);
QSystemTrayIcon (QtWidgets for one icon); a floating drop target window (Wayland can't place
it, and it's clutter).

### D45 — Start on login: the XDG autostart entry is the setting (2026-11-29, Accepted)

`platform/autostart.py` writes `$XDG_CONFIG_HOME/autostart/moltrex.desktop`, running this same
Moltrex (the running interpreter with `-m moltrex`, so a virtual environment and a distro
package both work without PATH) with `--background`. There's no copy in settings.toml: the
switch in Settings reads the file each time. KDE's System Settings → Autostart writes
`Hidden=true`, GNOME's tools `X-GNOME-Autostart-enabled=false`, and both count as off. Exec is
quoted (paths with spaces) and escaped twice, as the Desktop Entry spec requires; a line break
is refused (it could smuggle in a second key). Off by default. Windows (a Run key) comes in
Phase 3.

**Why:** two places that store the same switch eventually disagree, and then the switch lies.
The desktop's own tools already edit this file. **Alternative rejected:** a settings key that
Moltrex syncs to the file (it drifts the first time someone uses System Settings).

### D46 — Settings: one page with a section list, plain sections first, then "Advanced" (2026-11-29, Accepted)

Settings is a full page inside the window, laid out like qBittorrent's: a list of sections on
the left, the options on the right. The plain sections come first (**Downloads**, **Speed**,
**Behaviour**); under an "Advanced" divider come **File types**, **Connections**, **Network &
proxy** and **Troubleshooting**. Every change applies at once (no OK/Apply), is checked by the
core (`update_settings`), and an option changed from its default shows a ↺ to reset it.

**Why:** the owner likes rich, qBittorrent-style options, but most people should never need
them. A divider gives the depth without making anyone scroll past it, and instant apply
matches KDE and GNOME. **Alternative rejected:** two tabs, Plain | Advanced (the owner chose
the section list).

### D47 — The app icon: "Volcano" (2026-11-29, Accepted; its tray part Superseded by D48)

The icon is a volcano rim with lava pouring down in the shape of a download arrow, in the
Obsidian & Ember palette, with no background tile (like most KDE app icons). The tray gets a
one-colour version KDE can tint to match the panel. It's drawn as SVG and checked at 16 px,
where a detailed mark falls apart first.

**Why:** the owner picked it out of three concepts (Ember drop, Obsidian tile, Volcano): it's
the most distinctive, and ties the name, the theme and the job (downloading) into one shape.

### D48 — The tray shows the colour mark; the one-colour mark is for icon themes (2026-11-29, Accepted)

The tray icon is the colour small mark (`moltrex-small.svg`), the same as the header's. The
one-colour mark D47 planned for the tray ships as `moltrex-symbolic.svg` in the hicolor tree,
for desktops and icon themes that ask for it by name. Two drawings of the mark: a bolder one
for 16-32 px, the detailed one above. `moltrex/ui/icon.py` picks between them for the window
icon, and `scripts/render_icons.py` builds `data/icons/hicolor` with the same rule.

**Why:** Qt sends the tray a finished picture, so a one-colour icon can't follow the panel. On
the opposite panel it nearly vanishes, which the 16-22 px previews on dark and light panels
showed. Plasma recolours only an installed theme icon it loads by name, which a run from
source never is, and that path can't be checked until packaging. The colour mark reads on
any panel. Revisit with packaging (Phase 3): an installed `moltrex-symbolic` sent by name.

### D49 — "Same as the desktop": KDE's proxy, then the environment, asked per download address (2026-12-03, Accepted)

Refines D25's `system` mode. `platform/proxy.py` reads the desktop's proxy fresh at every
download start: on KDE, `kioslaverc`'s `[Proxy Settings]` (manual proxies in KIO's
`scheme://host port` form, `NoProxyFor` with `ReversedException`, and type 4's variable
names); KDE's "No proxy" is final. Without a KDE answer, `https_proxy`, `http_proxy`,
`all_proxy` and `no_proxy` (lowercase first, as curl). KIO's `socks://` becomes `socks5h://`
(names resolved by the proxy, as KIO and Qt do). The engine's hook is now `system_proxy(url)`,
and the route is picked once per download from the address it starts at; pools stay one per
route. Settings → Network & proxy says in one sentence what the desktop's proxy is (password
hidden), re-read as the section opens.

**Why:** the default setting promised to follow the desktop and connected directly instead.
A per-address answer is the only way a `no_proxy` list (the intranet, localhost) can work.
Reading fresh means a change in System Settings applies to the next download without a restart,
for the price of reading one small file. **Not covered:** proxy scripts and auto-detection
(PAC/WPAD, KDE types 2 and 3): running one needs a JavaScript engine. Moltrex uses the
environment then, else connects directly, and Settings says so. GNOME's proxy settings come with
the rest of GNOME (D16, Phase 10). A redirect to another host stays on the route the download
started with, like a connection that's already open.

### D50 — Keep awake: the portal's "suspend" inhibitor while downloads run, through jeepney (2026-12-03, Accepted)

While at least one download is moving and `app.keep_awake` is on (the default; a switch in
Settings → Behaviour), Moltrex holds an `org.freedesktop.portal.Inhibit` request with the
**Suspend** flag only. The desktop won't suspend on its own, but the screen still dims and
locks, and a suspend the user asks for still happens. `platform/sleep.py` makes the call;
`ui/awake.py` decides. It holds at once and lets go 15 s after the last download stops, so a
queue moving to its next download doesn't flicker the desktop's note. Switching the setting
off lets go at once. D-Bus calls run on one worker thread, never the GUI thread. The
inhibition is tied to our bus connection, so a crash can't leave it stuck. Checked on Plasma
6.8: the KDE portal turns it into PowerDevil's `AddInhibition(1, …, "Downloading files")` and
releases it on `Close` or disconnect.

**Why jeepney** (a small pure-Python D-Bus library, MIT, no compiled parts): PySide6's QtDBus
sends a Python `int` as D-Bus `int32`, and the portal rejects anything but `uint32` for its
flags. `QDBusInterface` doesn't convert either (both tried). The Secret Service (the
username/password prompt's "Remember") needs D-Bus too, so the dependency is earned twice.
**Rejected:** logind's `Inhibit("sleep", …, "block")`. It also blocks the user's own suspend
(the lid, the menu), which is hostile for a download manager, and "delay" mode only postpones a
suspend by seconds. The idle flag (8) would also stop the screen locking: not ours to decide.
**Not yet:** Windows (`SetThreadExecutionState`) comes with the Windows release (D15). Desktops
without the portal get no inhibition, logged once.

### D51 — The error card: one fix, plus "Try again" when the fix happens outside Moltrex (2026-12-03, Accepted)

Refines D31's one-button card. Each kind still has exactly one `Fix`. When that fix is done
somewhere else, the card also offers a plain "Try again": `Change folder…` (a full drive can
be emptied instead, a folder's permissions fixed), `Proxy settings…` (the proxy may be back) and
`Copy a bug report` (a passing glitch). "Proxy settings…" opens Settings at Network & proxy.
"Copy a bug report" puts Moltrex's version, the system, the error's kind, sentence and raw
detail, and the website as `scheme://host` on the clipboard, with a toast saying where to paste
it. Never the full link (signed links carry tokens), the file name or the folder (rule 4).

**Why:** after "Free up some space and try again", the card had no way to try again; the
roadmap's "Free up space" button would need Moltrex to free space, which it can't, and the user
does it in a file manager anyway. **Rejected:** a "Free up space" button that opens the file
manager (it shows the folder, not what's big); opening the issue tracker straight away (a
report should be read before it's sent).

### D52 — Site logins: a queued prompt, saved logins in the system keyring (2026-12-03, Accepted)

Completes D33 on the UI side. `ui/logins.py` turns `LoginNeeded` events into a queue of
questions, one site at a time; the sign-in dialog opens by itself whenever there is one. A
login typed once answers every download waiting on the same site. A refusal brings the prompt
back saying so, with the username (never the password) filled in. Cancel leaves the download
on "Sign-in needed"; its card's "Sign in…" asks again, or, after a restart (the core no
longer knows which site asked), tries the download again so the site asks afresh.

"Remember for this site" saves to the desktop's Secret Service (`platform/keyring.py`,
through jeepney as in D50): one item per site, attributes `xdg:schema`
(`io.github.moltrex.SiteLogin`), `site`, `username`, the password as the secret, labelled
"Moltrex: host". A saved login answers its site with no prompt. A refused saved login is
deleted. Unticking the box deletes the saved login for that site. Keyring calls run on one
worker thread, because a locked wallet opens the desktop's unlock prompt and waits for the user.
Without a keyring the box isn't offered. Checked against KWallet (ksecretd) on Plasma 6.8:
save, find, replace and forget, with non-ASCII passwords.

**Why:** golden rule 4 and D33: a password only ever lives in the scheduler's memory for one
job, or in the keyring the user chose; never in our files, a property QML can read, or a log.
The realm is the server's text and is shown as plain text only, so it can't turn into markup.
**Rejected:** popping a prompt per download (a queue of downloads from one site would
ask N times); the `keyring`/`secretstorage` packages (they bring `cryptography` for the
protocol's encrypted transfer, which guards nothing here: only the user's own processes see
the session bus, and they could ask the keyring directly).

### D53 — First run: a welcome card where the empty list is, never a popup (2026-12-03, Accepted)

The owner's choice from three (a card, a one-time dialog, nothing). On a first run the empty
list shows a card. It says where files will go (the download folder, and whether they're
sorted by type), offers **Add link** and **Change folder…**, and gives the tip that Ctrl+V on
the window or a drop adds links. It goes for good (`app.welcomed`) when hidden or when the
first download is added, so an emptied list later shows the plain "No downloads yet". Each
other empty view says what it's for ("Nothing downloading right now", "Nothing needs
attention" …). Ctrl+V on the window opens the Add dialog, which already picks up a copied link
(D44); a text field with the focus keeps its own paste.

**Why:** a first look should show the app and the one thing to do, not a dialog to get past.
The folder is the only choice that matters before the first download, and the card puts it one
click away. **Rejected:** a welcome dialog (a popup before the user has done anything); no first
run at all (the folder choice would be buried in Settings). The browser step joins this card in
Phase 10.

### D54 — Translation: Qt's own tr() pipeline, the core's words marked without Qt (2026-12-03, Accepted)

Every word people read goes through Qt's translation system, so a language is a translator's
job, never a programmer's. Three sources, one tool (`pyside6-lupdate`) and one template
(`translations/moltrex.ts`, collected by `scripts/translations.py`):

* **QML:** `qsTr()`, with `%1` gaps filled by `.arg()` and counts as `qsTr("%n links", "", n)`.
* **The UI's Python:** `translate("Context", "...")`, Qt's own function under its own name,
  because lupdate finds calls by name. Positional arguments only (lupdate silently skips a call
  with keyword arguments); a count is the fourth argument; other values go in with `.format()`.
* **The core**, which can't import Qt (golden rule 1): its sentences sit in a pure-Python
  `QT_TRANSLATE_NOOP("Core", "...")`, which lupdate also finds by name, or in
  `Plural.translate("Core", "... %n ...", None, n)` for a count, the one shape lupdate turns
  into a plural message. They travel as `Words` (the English text, the count and `{named}`
  values) and the UI shows them with `say()`. The error table (D12) is looked up by kind;
  refusals (`CoreError.words`) and settings checks (`why_invalid`, now whole sentences) carry
  their `Words`. Logs, bug reports, the IPC protocol and terminal lines keep the English.

Sentences are whole: nothing is glued from pieces (" of this type", " left"), since another
language orders them differently. English has two plural forms and Moltrex ships no English
translation, so a sentence that reads differently for one thing ("1 link ready") is its own
sentence without a number, and the `%n` one gives every language all its forms. A value from
outside (a server's realm) is never put in through chained `.arg()`, which would read a `%2`
inside an earlier value. At start-up `ui.words.install()` loads
`ui/i18n/moltrex_<language>.qm` for the desktop's language, and Qt's own words only with it,
so a window never mixes two languages.

**Held by tests:** the template must match the code (`--check`; it has no line numbers, so it
changes only when a string does); the core's markers must have a shape lupdate reads, and no
`CoreError` or `Words` may be built from an unmarked string; and a **pseudo-translation**
(every string turned into `⟦itself⟧`) opens the real window on the welcome card, the Add
dialog, the list and the error card, the close, clear-history and sign-in dialogs and every
Settings section, and fails on any visible text with a word outside the brackets, whatever
layer it came from. **Not yet:** numbers keep a dot (the user's number format comes with the
first translation), and category names stay the folder names on disk ("Videos") until those
folders are translated with them. **Why:** Qt's pipeline is what translators and Weblate already
know, costs nothing at run time, and the pseudo-translation proves "every string" instead of
trusting a grep. A translation is found by its English source text, as in every Qt app, but
the UI never decides anything by reading English: it picks a sentence by `ErrorKind` or gets
the `Words` the core chose. **Rejected:** gettext beside Qt (two systems for one UI); message
ids instead of English source texts (Qt's tools key on the source, and a template of ids gives
translators nothing to read).

### D55 — The window is built the first time it's needed; the tray lives beside it (2026-12-03, Accepted)

The owner's choice, from measurements on Fedora KDE Plasma (Wayland, NVIDIA). Creating a Qt
Quick window, even one never shown, loads the GPU drivers: about 70 MB of NVIDIA and Mesa
libraries (`libnvidia-gpucomp`, `libLLVM`, `libgallium`). A login start that waited in the tray
with a hidden window used 216 MB, against Phase 2's 150 MB budget. So `Shell.qml` is now the
QML root: it holds the one tray icon and builds `Main.qml` on first need (an ordinary start, a
desktop with no tray, the tray's Show or "Add link…", or a second launch). Waiting in the tray
measures 118 MB with 200 downloads listed. The first open costs about 0.23 s, once; after that
the window is kept, because destroying it on hide gave back about 3 MB (the drivers stay
loaded), not worth a rebuild and a lost scroll position each time.

**Why:** most people start Moltrex at login and rarely open it, so the tray-only state is the
one that should be small; the one-time 0.2 s is the cheapest place to pay. **Rejected:**
keeping the window always built and raising the budget (216 MB to show an icon); destroying the
window whenever it hides (measured: almost nothing freed). One tray for the session, not one
per window, so the icon never blinks out and back when the window is first built.

### D56 — A download's browser cookies are saved with it until it ends (2026-12-03, Accepted)

Settles the open question due before Phase 3; the owner's call at the Phase 2 gate, on Claude's
recommendation. It supersedes only D24's "memory-only": the scoping, the per-download jar and
"never a raw `Cookie:` header" all stand. The cookies the browser gives for a download (only
those for that download's address, as the extension already sends them) are saved with the job
in the queue database (0600 with its -wal/-shm, D20), in their own table rather than in
`RequestInfo`, so no code path that copies or shows a job can carry them along. They're deleted
in the same transaction that marks the job finished or removes it, and they never reach logs,
error details, bug reports or events (golden rule 4). When saved cookies no longer work after a
long pause, expired-link refresh (Phase 3) gets fresh ones from the browser.

**Why:** the shipping line promises that a download survives a reboot, and for a download
behind a login, memory-only cookies break exactly that: after a restart it could only continue
after a trip back to the browser. The added exposure is small: the file is readable only by the
user, who already has the browser's own cookie store unencrypted in the same home folder
(Firefox), and Moltrex keeps only one site's cookies, only until the file is done.
**Built** (2026-12-04): queue schema 4. A foreign key with `ON DELETE CASCADE` and a trigger on
the job turning `done` make the database itself delete them in the same write, so no code path
can forget to. Cookies that expired while Moltrex was closed are left out at the next start.
**Rejected:** memory only (breaks resume after a reboot for logged-in downloads); the Secret
Service keyring (encrypted, but locked at a login start, so `--background` couldn't resume until
the user unlocked it, and KWallet may prompt); a separate cookie file (one more 0600 file to
keep in step with the queue, for no gain over the database's own transactions).

### D57 — Moltrex asks "Download with Moltrex?" in its own window; "Download without asking" is the other mode (2026-12-03, Accepted)

The owner's call at the Phase 3 design pass (mockups: https://claude.ai/artifact/4bu3zyP4kRcJKimZXbyLwm),
choosing options C and D. When the browser starts a download that passes the rules (D58), the
extension **pauses** the browser's copy and tells the app, and the app asks in a small window
of its own: the file, its size, "Save to" (sorted by type, D30) with the space left after it,
"Download with Moltrex" (Enter), "Let the browser download it" (Esc, which makes no rule:
D64), and a tick box **"Do the same for <site> from now on"** that turns the answer into an
Always or Never site rule. "Yes" cancels and erases the browser's copy; "No" resumes it, so nothing about the
original request (POST body, cookies, referrer) is lost. **D, the other mode:** set to "Download
with Moltrex" (or Always for the site), Moltrex takes it without asking and a notification
offers "Let the browser have it". The same notification is the fallback if the question
window can't be raised in front of the browser.
**Why:** it works the same in every browser and from one QML codebase (the Add dialog's parts),
and it can show what only Moltrex knows (where the file goes, free space, later "you already
have this"). IDM and Free Download Manager ask from the app for the same reasons.
**Rejected:** the extension's toolbar popup (Firefox 149+ and Chrome 127+ can open it without a
click, but Firefox refuses while other browser UI shows, and its download panel opens exactly
then; Chrome hides new extensions in the puzzle menu; it closes on any outside click); a card
drawn on the page by a content script (absent on browser pages, the PDF viewer and address-bar
downloads, asks in background tabs, and the page can cover or restyle it).
**To verify in the host stub:** that KWin (and later Mutter) raises the question window over the
browser on Wayland without an activation token; if not, the notification leads.

### D58 — Moltrex owns the browser rules; the extension keeps a cached copy (2026-12-03, Accepted)

The owner's call at the same design pass. The rules (ask / take without asking / leave to the
browser; skip files under N MB; file types left to the browser; sites set to Always or Never;
the bypass key; the right-click menu; private windows) live in `settings.toml` (D19) as a
`browser` section. Moltrex shows them under Settings → Browser, and the extension's options page
edits the same rules through the app over the native-messaging port. The extension keeps a
cached copy, kept in step by the app, so it decides instantly and without a round trip; when
Moltrex isn't running the options page says so, offers "Start Moltrex", and nothing is taken
anyway. Catching downloads in private windows is off by default.
**Why:** one list for every browser: "Always for this site" said in Firefox holds in Brave and
Chrome, the rules are backed up and validated with the other settings, and the protocol has
one owner for them. **Rejected:** the extension's own storage (each browser drifts apart,
Moltrex can't see the rules, and browser sync only helps on computers that have Moltrex
anyway). **Follows:** the app must be able to push rule changes to the extension, so
`docs/PROTOCOL.md` needs the app-to-extension direction from the start; the bypass key needs a
small content script on every page to see the modifier held during the click (no new permission:
cookie access already needs every site).

### D59 — The browser protocol: sessions on D35's socket, request ids, feature names, the app as the one validator (2026-12-03, Accepted)

`docs/PROTOCOL.md` and `docs/protocol.schema.json` define v1, and a test keeps them and
`ipc/protocol.py` in step. The shape:
- **One socket, one framing** (D35). A connection that opens with `hello` becomes a **session**
  that stays open and carries messages both ways, so the app can push rule changes (D58) and
  ask the extension to open a page (the expired-link refresh). D35's second-launch requests keep
  working unchanged.
- **Requests carry an `id` and replies a `re`**, and replies come in any order. A `catch` waits
  while the user decides, maybe for minutes, and the popup's status requests must not queue
  behind it.
- **Versions:** `hello` lists the majors the extension speaks, and the app picks the highest
  common one. `hello`'s core fields never change, so even a too-new extension is turned away with
  a readable `version` error. **Additions within v1 go behind feature names** in
  `hello`/`welcome`, so most changes never need v2. A v2 app keeps v1 for at least two releases,
  because a distro's Moltrex lags the store's extension.
- **The host checks only framing and the envelope; the app checks everything**, in one parser.
  The rules about what's safe (which cookies may cross, which headers) then live in one place, and
  the host stays a thin relay with nothing of its own to keep compatible.
- **Connections are made on demand.** `hello`'s `start` lets the host start Moltrex only for
  actions that need it (a catch, the right-click menu, *Start* or *Open Moltrex*). A browser
  starting up never launches Moltrex, and the extension closes an idle port after 5 minutes.
  Correctness never depends on the port staying open: every `welcome` carries the rules and
  their revision.
- **Secrets:** a cookie's value never appears in a repr, a log or an error message, and v1
  takes only `user-agent` and `accept-language` as headers. Other header names are ignored, not
  refused, so later extensions can send more.

**Why:** the extension in a browser and the Moltrex from a distro update on different days, so
the contract must survive both being older than the other, and it freezes once the extensions
are in the stores. **Rejected:**
- a request/reply connection per message, as D35's second launch does: no way for the app to
  push, and no way to answer slowly;
- full validation in the host as well: two parsers to keep in step, and the host would need
  updating with every new message;
- a long-lived port opened at browser start: a Python process and a service worker kept alive
  all day for nothing, and Firefox's MV3 event pages don't promise it anyway;
- a localhost HTTP or WebSocket server: a network port, which D6 rejected.

### D60 — Moltrex writes the per-user native-messaging manifests at every start (2026-12-03, Accepted)

Builds on D18's findings. `platform/native_messaging.py` knows where each browser looks and
writes Moltrex's manifest there (`io.github.darkcodegd.moltrex`, pointing at the
`moltrex-nmhost` next to the running Python): Firefox in `~/.mozilla/native-messaging-hosts`,
and each of Chrome, Chromium, Brave, Edge and Vivaldi in its own
`~/.config/<folder>/NativeMessagingHosts`. A manifest is written only for a browser that has run
on this account (its folder exists). The install runs **at every start**, off the main thread,
and writes only what's missing or different. The extension ids are Firefox's Gecko id
`moltrex@darkcodegd.github.io` and a Chromium dev id pinned by the public key in
`extension/chromium-dev-key.txt`. Its private key was destroyed: unpacked loading needs only
the public half, and the Chrome Web Store assigns its own key, whose id joins in Phase 10.
**Why:** at every start rather than once, because a browser installed later, a moved
checkout or an updated install would otherwise leave a manifest pointing at nothing, and the
extension would just say "Moltrex isn't installed". Only for browsers that have run, so
Moltrex never leaves `~/.config/google-chrome` behind for someone who doesn't use Chrome.
**Rejected:** writing for every known browser up front (clutter, and a manifest for a browser
installed later works anyway after the next start); an explicit "set up browsers" step for
users (one more thing to forget, for no safety gain); system-wide manifests from the app
(they need root, so they belong to the .rpm/.deb packages in Phase 10).

### D61 — The extension: one TypeScript source, two builds, a bridge that dials on demand (2026-12-04, Accepted)

`extension/` is TypeScript (strict, `tsc --noEmit` for types) bundled by **esbuild** into one
classic script, built twice from one source by `scripts/build.mjs`. **Firefox** gets an MV3
event page with the Gecko id and a minimum of Firefox 140 (the ESR). **Chromium** gets a service
worker with the pinned public key and a minimum of Chrome 121. The ids live in
`extension/identity.json`, and a Python test keeps it in step with `moltrex.nmhost`. The browser
API is Chrome's promise-based `chrome.*`, which Firefox serves too, typed by `@types/chrome`.
There's no polyfill. **vitest** runs the tests (D10). `npm test` also runs Firefox's linter
with warnings as errors.

Firefox's data-consent key says `required: ["none"]`: the extension sends nothing to us or
any server. A download's URL, headers and cookies go only to the user's own Moltrex, on the same
computer, through native messaging.

The dev loop is **web-ext** for both families, so contributors need no browser account and no
store. Dev builds carry a probe that says hello once at startup, never starting Moltrex, and
logs whether it got through. esbuild removes it from release builds (`__DEV__`).

npm 12 blocks dependencies' install scripts unless `allowScripts` lists them. esbuild's is
explicitly denied: it only checks its binary, which comes as an optional dependency anyway.

The first module is `src/bridge.ts`:
- it opens a port only when there is something to say, and sends `hello` first;
- it matches replies by id, in any order;
- it hands events and the app's own requests to their handlers, always replying to a request;
- when the port drops, every pending request fails with `unreachable`;
- it closes the port after five minutes with nothing pending (PROTOCOL.md). *Amended by D72:
  the background's bridge has no quiet limit; it stays connected while Moltrex runs.*
It reaches no browser globals: the port and the clock are injected, so the tests use fakes.

**Why:**
- One source with a manifest per family, because the two differ only in how the background
  runs and how the extension is identified.
- esbuild, because the extension is a few small modules: a bundler with plugins and a dev server
  would be more machinery than code.
- No polyfill, because MV3 Chrome and Firefox 140 both have promise-based `chrome.*`, and a
  polyfill is one more dependency in code that handles cookies.
- The dev probe, because "is this browser reaching Moltrex?" is the first question in every
  dev session, and the answer belongs in the console at startup.
- Install scripts off, because the extension's dependencies run on contributors' machines and
  in CI, and none of them needs one.

**Rejected:**
- WXT, Plasmo or Vite. Each adds a framework layer over a small codebase, and the manifest
  we'd have to reason about through its abstractions.
- `webextension-polyfill`: not needed in MV3.
- A single manifest with both `scripts` and `service_worker`. Both browsers accept it with
  warnings, but each store wants a clean manifest, and Chromium would also carry the Gecko id.

### D62 — Google Chrome reads native-messaging manifests from its profile folder (2026-12-04, Accepted)

Found while verifying D61's dev loop on Fedora 44. **Google Chrome 158 looks for
`NativeMessagingHosts/` inside its `--user-data-dir`**. Given a throwaway profile, it logged
"Can't find manifest for native messaging host" even though `~/.config/google-chrome/
NativeMessagingHosts/` held the manifest. A copy inside the profile folder connected at once.
Brave reads the fixed `~/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts`, whatever
the profile (D18), and that is unchanged.

For users this changes nothing: Chrome's default profile folder *is* `~/.config/google-chrome`,
where D60 already writes. Someone who runs Chrome with a custom `--user-data-dir` needs the
manifest copied there. Settings → Browser's connection check will say so (Rules item).
`npm run dev:chrome` uses a kept dev profile (`extension/.dev-profiles/<browser>`) and copies
Moltrex's registered manifest into it on every run.

**Why:** test on the real browser before trusting a fact that came from a sibling. D18's spike
had only Brave, and the installer must work for Chrome, the most common one.
**Rejected:** having the installer also write into every Chrome profile folder it can find.
The default profile already works. Custom profile folders can live anywhere, and finding them
means guessing from command lines.

### D63 — The browser rules in settings.toml, and one worker thread for every browser session (2026-12-04, Accepted)

How D58's rules are stored and served.

**Stored** as settings.toml's `[browser]` section, in the settings model like every other option
(D19):
- `when`, `min_size_kib`, `skip_types`, `always_sites`, `never_sites`, `bypass_key`,
  `context_menu` and `private_windows`.
- Lists are space-separated words, as `[organise]`'s already are. Sites are two lists rather
  than one list of tables. A site in both lists stays in the browser ("never" wins).
- The settings model checks what's inside a list through a new `Rule.check`. A hand-edited
  mistake falls back to the default with a logged reason, as every other option does.
- `browser/rules.py` maps this section to the protocol's rules object and back. Sizes become
  bytes, rounded to the nearest KiB when stored. Lists are lower-cased and de-duplicated.
  Each site is checked before the lists are joined, because "a b" would otherwise become two
  sites. A test caught exactly that.

**Served** by `browser/side.py`, the `ipc.server.Browser` (D59):
- Everything that waits on the core, or writes to more than one session, runs on one
  `moltrex-browser` worker thread, in arrival order. `set_rules` records the new rules before
  the `SettingsChanged` it caused is handled, so the browser that made the change gets one
  reply, every other browser gets one pushed `rules` event, and no one gets an echo.
- `rev` counts changes since Moltrex started (PROTOCOL.md).
- `welcome` lists only the features this Moltrex has (`rules`, `status`). `catch` and `add`
  join when they land.
- Every session socket has a 5-second send timeout (`SO_SNDTIMEO`). A host that stops reading
  ends its own session instead of blocking the writer forever.
- `display_name` moved from `ui/format.py` to `core/filenames.py`, so the popup's status and
  the window name a download the same way.

**Why:**
- The settings model, because the rules are settings: one file, one validator, the same
  forgiving load and strict change.
- Two site lists, because a TOML list of tables is harder to edit by hand and to diff, and a
  site has only two modes.
- One worker thread, because its ordering is the cheapest correct way to avoid echoes. It also
  keeps the connection threads free to read, and the core thread free of socket writes.
- A per-run `rev` rather than a stored one, because nothing can compare a revision across a
  restart: every session ends when Moltrex quits.

**Rejected:**
- A separate rules file: a second validator and backup story.
- A stored revision counter: a write per change, for nothing.
- Pushing from the core's event callback: a socket write on the core thread.
- Remembering which session made a change in a shared variable: racy with two browsers
  changing rules at once.

### D64 — The question window: a window of its own built on first use, and the site a rule is for (2026-12-04, Accepted)

How D57's question is built:
- **A separate top-level window** (`qml/QuestionWindow.qml`), not a dialog inside the main
  window. `Shell.qml` builds it the first time a question comes and keeps it.
- **Built from the Add dialog's parts.** "Save to" became one component, `SavePlace.qml`,
  shared by both. Each owner writes its own hint line: several links' folders for the Add
  dialog; for the question, one file's place, the room left after it, and a warning when it
  won't fit.
- **`ui/questions.py`** is the asker, safe from any thread. It shows one question at a time
  ("N more waiting" on the title row). A withdrawn catch leaves without an answer. Closing
  Moltrex answers every question still waiting with "let the browser have it", so nothing in
  the browser stays paused.
- **The theme binding moved from `Main.qml` to `Shell.qml`.** It holds for every window,
  including when the main one was never built.
- **The site** that "Do the same for <site>" means is the host of the page the download was
  clicked on, else the referrer, else the file's own host, without `www.`
  (`browser.question.site_of`).

**Why:**
- A window of its own, because a tray start (D55) has no main window to put a dialog in, and
  building one for a question would load the GPU drivers for a 540 px question.
- On first use, for the same reason.
- The page's site, because a release on github.com comes from another host, but people think
  "github.com". A rule covers subdomains, so `lumen-linux.example` also takes
  `mirror.lumen-linux.example`.

**Rejected:**
- A dialog in the main window: absent in tray mode, and it shows the whole window.
- The file's host for rules: CDN names people don't recognise, and rules that never match the
  next file from the same page.

**Closing the window makes no rule (2026-12-04, from the owner's first hands-on test).** Esc
and the window's × still let the browser have the download, but they never save "Do the same
for <site> from now on", even with the box ticked: they call `Questions.dismiss()`, and only
the two buttons pass the tick box on. **Why:** closing feels like backing out. A box ticked
and then closed must not quietly hand a site to the browser for good, and a Never rule is
hard to notice afterwards because that site simply stops asking.

**Found while building it:**
- A window sized by binding `height` to its contents loses that binding the first time its
  size limits change, because the platform writes `height` back. It's assigned in `fit()`
  instead.
- A size passed back from QML arrives as a float, so `destination()` takes any non-negative
  number.

### D65 — Catching: one rule order on both sides, the app judges again, the browser's own address (2026-12-04, Accepted)

How a `catch` is handled (D57, D58):
- **One order for the rules**, written down in PROTOCOL.md: privacy, the site's rule, `when` is
  leave, file type, size, then take or ask. The extension and the app run the same cases
  (`docs/protocol-rules-cases.json`), so they can't drift apart without a test failing on one
  side. "Always" for a site beats the size and type rules and `when = leave`, because the user
  named that site on purpose. Privacy beats everything.
- **The app judges every catch again** with its current rules before asking. It also asks the
  core whether it can fetch the link at all (`CoreAPI.handles`), so nobody is asked about a
  download Moltrex would then refuse.
- **The job gets where the download ended up** (`final_url`, else `url`). The first draft took
  `url`, so that every resume would get a fresh redirect. The end-to-end run in real Chrome
  (`scripts/e2e_catch.py`) proved that wrong: Chromium's `url` starts the redirect chain, and
  a page's `<meta refresh>` counts as a redirect, so `url` was the HTML page that led to the
  file, and Moltrex saved that page under the file's name. Both addresses still select the
  cookies. A signed link that expires before a resume is the expired-link refresh's job
  (Phase 3).
- **The cookies are checked again** against both hosts (RFC 6265 domain-match: host-only
  cookies need the exact host, and a domain cookie never matches an IP address). Only
  `user-agent` and `accept-language` cross from the headers; anything else is dropped.
- **No window, no question.** The browser side always holds an `AskRelay`. While no window is
  lent to it (a start without the UI, or the window closing), a catch is answered "let the
  browser have it" at once, so a browser download never waits paused for nobody.
- **The extension never leaves a download paused for good.** It pauses only what the cached
  rules would catch. It notes each paused download in `storage.session` until it's settled, and
  a restarted background resumes any that were left over. Any failure (Moltrex not running,
  the line dropping, an answer it doesn't know) resumes the browser's copy. A cancel in the
  browser is withdrawn the moment the catch has an id, even if the session was still opening.
- **"Do the same for <site>"** moves the site into the Always or Never list (out of the other).
  The change is pushed to every browser before the `caught` that caused it, so its
  `rules_rev` is already the new one.

**Why:**
- Two copies of a rule engine in two languages drift apart unless the same cases bind them.
- The app owns the rules (D58), so its judgement is the one that counts.
- Only `final_url` is surely the file: a browser's `url` may be a page before it.

**Rejected:**
- Trusting the extension's verdict: its copy of the rules may be a moment old.
- Downloading `url` (for fresh redirects on resume): it can be the page, not the file.
- Asking with no window by building one: in a start without the UI there's nothing to build.

### D66 — Dogfood builds: Firefox signed unlisted as x.y.z.<commit count>, Chromium loaded unpacked (2026-12-04, Accepted)

How the owner runs the extension every day before the stores (docs/DOGFOOD.md):
- **Firefox:** `npm run sign:firefox` (`extension/scripts/sign.mjs`) signs the release build
  on AMO's **unlisted** channel with the owner's own API keys, read from the environment.
  Its version is package.json's plus a fourth part, the commit count
  (`withBuildNumber`). It signs only a clean commit and uploads that commit's source
  (`git archive` of `extension/` and `data/icons`).
- **Chromium family:** `dist/chromium` is loaded unpacked in the everyday browser. The pinned
  key (D60) keeps its id equal to the one Moltrex registers.
- **The app:** the existing menu entry and "Start Moltrex when I log in" already run the
  checkout's `.venv`, so no separate autostart piece was needed.

**Why:**
- Unlisted, because a temporary add-on is gone at the next Firefox restart, and a listed one
  would publish a pre-release to everyone. Unlisted is free, private and checked automatically.
- AMO signs each version only once. The commit count grows with every commit on `main`, needs
  no bookkeeping, and stays below a later `1.0.0`, so the listed release replaces it cleanly.
- A clean commit only, so the signed `.xpi`, its version and the uploaded source all describe
  the same code. The source goes along because esbuild bundles the background script, and
  AMO's policy asks for the readable source of machine-generated code.
- Keys from the environment, because web-ext reads `WEB_EXT_API_*` itself, so the secret is
  never on a command line (visible in `ps`) or in the repo.

**Rejected:**
- Bumping package.json for every signing: noise in every commit, and easy to forget.
- Self-hosting an update manifest (`update_url`) so the add-on updates itself: a server to run
  for one user. Opening the new `.xpi` takes two clicks.
- Firefox Developer Edition with signing turned off: it isn't the owner's everyday browser.

**Amended 2026-12-04, remembered keys:** typing the keys into environment variables by hand
lost the owner in six steps. Now `npm run sign:firefox` asks for them the first time, with
prompts that name AMO's own labels, catches a swapped or wrong paste, hides the secret, and
offers to remember them in `~/.config/moltrex-dev/amo-keys.json` (folder 0700, file 0600,
outside the repository, the way SSH keeps keys). The environment still wins when set.
`--new-keys` forgets them after a revoke. A yearly reset of the laptop just means one more
prompt, with a fresh pair from AMO. The trade-off is that the secret sits on disk, readable by
anyone who gets into the owner's account. That's the same exposure as their SSH keys and their
browser's saved passwords, and the alternative was not signing at all.

### D67 — The popup and options page ask the background; they never start Moltrex on their own (2026-12-04, Accepted)

How D58's popup and options page are built (`extension/src/popup.ts`, `options.ts`, `pages/`):
- **The pages ask the background** with `runtime.sendMessage({moltrex: ...})`
  (`pages/service.ts`), and the background answers through its one Bridge. No page opens a
  native port of its own. Every reply carries the connection (connected / stopped / missing),
  the rules, and the status or problem when there is one.
- **Only the extension's own pages are answered.** The sender must have the extension's id
  *and* an address inside the extension. A content script shares the id but has the web page's
  address, so the bypass-key script to come can't change rules.
- **Nothing starts Moltrex by being opened.** "look" uses `start: false`. Only *Start Moltrex*
  and *Open Moltrex* send `start: true`. While connected, the popup asks for the status once a
  second (PROTOCOL.md). While not connected, it doesn't ask again on its own, since each look
  starts the native host once.
- **"Catch downloads" is `when`.** Off sets `"leave"` and remembers the mode it had
  (`storage.local` `catchWhen`). On goes back to that mode, else `"ask"`.
- **The popup's site row edits the rule that really decides:** the longest listed site
  covering the tab's host (`rules.siteRule`), so on `files.example.org` it shows and changes
  an `example.org` rule. "Ask" removes that rule.
- **Words and numbers as the window has them:** sizes 1024-based ("2.24 GB"), times like
  "4 min", a threshold as typed ("1 MB", kept on one line). Sites and file types are checked
  with the app's own patterns before they're sent, and the app checks again (`invalid`).
- **Plain English for now.** The app's strings are translation-ready (D54), but these pages'
  are not yet. They move to `_locales` with the first translation (ROADMAP, After 1.0).

**Changed from the mockups** (https://claude.ai/artifact/4bu3zyP4kRcJKimZXbyLwm), found while
building:
- With catching off, the mockup said "everything stays in the browser", but a site set to Always
  still goes to Moltrex (D65's order). The line now says so, the site row isn't dimmed, and
  "Leave it to the browser" mentions Always sites.
- The popup lists three downloads, then "and N more in Moltrex". With more rows, the buttons
  fell outside a browser's ~600 px popup in the screenshots.
- On a window narrower than 640 px, the options page hides its section list. Otherwise the
  list fills the first screen before any setting.

**Why:**
- One port and one session per browser, so the app pushes rules to one place, and a popup that
  opens and closes a hundred times a day costs nothing.
- The origin check, because `runtime.onMessage` also hears content scripts, and those run
  inside pages anyone can write.
- Never starting on open, because opening a popup to check something mustn't launch an app
  (PROTOCOL.md's rule for `start`).

**Rejected:**
- The popup connecting natively itself: a second session for every open, and a second copy of
  the rules.
- Polling while Moltrex is down: one native-host process every second for nothing.

### D68 — Settings → Browser: the same rules in the window, and a check that also repairs (2026-12-04, Accepted)

**Decision:** The window gets a Browser section (not under Advanced): when a download starts,
skip small files, types left to the browser, Always and Never sites, the bypass key, the
right-click entry and private windows. They are the extension's options page's rules (D58, D63),
saved in `settings.toml` `[browser]` through the core like every other setting, checked by the
core's own patterns and pushed to every connected extension by the existing rules event. At the
end, **Check browser connection** lists each browser that has run on this account:
- "Connected now" when an extension of its family has a session open (`BrowserSide.open_families`);
- "Set up just now" when its manifest was missing or outdated and the check wrote it;
- "Ready" otherwise, or "Can't reach Moltrex: …" when the manifest can't be written.

How it's built:
- **`browser/reach.py`** runs `native_messaging.check`, then `install`, and reports the
  difference. It drops browsers that never ran here, and creates nothing for them.
- **`ui/browsers.py` `BrowserCheck`** runs the check on a thread of its own (golden rule 2) and
  hands the result back to the Qt thread as plain lines and a summary. The composition root
  (`app.py`) builds the checker, so the UI imports neither the core's side nor the host path.
  Without a checker the row is hidden.
- **The minimum size is typed in MB** (stored in KiB, `scale: 1024`, up to two decimals, "," or
  "."), as the options page shows it.
- **Manifests are written through a unique temporary file.** The start's set-up thread and a
  check can write the same manifest at once. With one shared temporary name, the second rename
  found nothing and reported a ready browser as unreachable (found by the full test run,
  guarded by `test_two_writers_at_once_both_end_ready`).

**Why:**
- The owner should be able to set the rules where they already set everything else, without
  opening a browser, and the window and every browser stay in step because there's one copy.
- Checking also repairs, because a missing or outdated manifest has exactly one fix, the one
  every start already applies (D60). A button that only reported it would make the user
  restart Moltrex to fix it.
- "Connected" is by family, because an extension's `hello` says only "firefox" or "chromium":
  with Chrome and Brave both open, both show as connected. What the user wants to know is
  whether their browser can reach Moltrex at all, and that much is exact.

**Rejected:**
- A check-only button: it would show a problem and leave the fix to a restart.
- Listing every supported browser: a "Not set up" line for six browsers nobody uses here is
  noise, and writing manifests for them would leave folders behind (D60).
- Telling Chrome from Brave by asking the extension for the browser's name: possible later
  through `hello`, but not worth a protocol change while the family answers the question.

### D69 — The right-click menu: the user's choice beats the rules, privacy doesn't, and a click always downloads (2026-12-04, Accepted)

**Decision:** "Download link with Moltrex" appears on http(s) links while `context_menu` is on.
A click sends `add` (`start: true`) with the link's own cookies from the tab's cookie store
(Firefox containers included), the page or frame as referrer, and the browser's user agent and
language, the same scoping as a catch (`catcher.cookiesFor`, golden rule 4). The app adds it at
once.
- **No catching rule applies:** "leave", Never sites, skipped types and the size floor are for
  downloads Moltrex *catches*. Here the user picked Moltrex for this one link.
- **Except private windows:** while `private_windows` is off, a private window's link never
  reaches Moltrex, not even its cookies. The extension doesn't send it, and the app turns one
  down anyway (`PRIVATE_LEFT`), because the app is the one that decides (D59).
- **A click always ends in a download.** When the link stays in the browser (private, a link
  Moltrex can't fetch, Moltrex unreachable or refusing, an older Moltrex without `add`), the
  browser downloads it. A private one stays private: Firefox downloads with `incognito: true`.
  Chromium's background can only download into the normal profile, so it opens the link beside
  the tab in that same private window instead. The extension's own downloads are never caught.
  `onFallback` carries why, for the "says why once" notice of the fallback item.
- **The entry is made when the extension is installed or the browser starts**, and shown or
  hidden when the rules' `context_menu` changes. Both browsers keep it while the background
  sleeps. It needs `contextMenus`, which shows no install warning in either browser.

**Why:**
- A right-click is the most explicit thing a user can do, and second-guessing it with rules
  written for automatic catching would make the entry feel broken.
- The private promise is printed in both settings pages ("Moltrex never sees a private window's
  files or cookies"), and nothing a click does may break it quietly.
- Falling back instead of failing: the user wanted the file. "Moltrex isn't running" is a
  reason to say something, not to lose the click.

**Rejected:**
- Treating the click like a catch (asking, honouring Never sites): the user already answered.
- Showing the entry on every link and refusing `blob:` and `data:` ones after the click:
  `targetUrlPatterns` keeps it off links Moltrex could never fetch.
- Chromium downloading a private link through `downloads.download`: it would land in the normal
  profile's download list, a privacy leak worse than not offering the entry.

**Tested:** `extension/test/linkmenu.test.ts` (11), `tests/browser/test_side.py` (`add`), and
`scripts/e2e_catch.py chrome`, which fires the browser's own `onClicked` in the real service
worker and checks the file arrives through Moltrex with the login cookie and referrer.

### D70 — The bypass key: a tiny content script, real clicks only, the next download within 15 s (2026-12-04, Accepted)

**Decision:** D58's content script. `extension/src/content.ts` runs in every frame of every page
from `document_start`. When a click is *trusted* (`event.isTrusted`, made by a person, not by
the page's script) and the **exact** combination from `bypass_key` is held (with "alt",
Ctrl+Alt doesn't count), it sends the background one fixed message, `{moltrex: "bypass"}`. The
background accepts that only from its own content script inside a tab (`fromContentScript`),
and arms a one-shot (`Bypass`, kept in memory and `storage.session`). The catcher asks the
one-shot first: the next download to start within 15 s stays in the browser, untouched, and
uses it up.
- The script reads its key from the cached rules in `storage.local` and follows changes there.
  It reads nothing from the page and sends nothing from it. Its bundle is ~1 KB: it imports
  only `held`, and a build test keeps the bridge and catcher out of it.
- No new permission: `<all_urls>` was already there for cookies.

**Why:**
- The browser never says which click started a download, so the link between the two has to be
  time. 15 s covers a redirect or a slow server, and one download uses it up. A download that
  starts by itself inside those seconds stays in the browser, which is harmless: the user can
  still send it with the right-click menu.
- `isTrusted` and the sender check, because content scripts run inside pages anyone can write.
  Still, the worst a page could do with the bypass is leave a download to the browser.
- Exact combinations, because a user who picks Alt doesn't expect Ctrl+Alt+click, which some
  desktops and sites use for other things, to count.

**Rejected:**
- Sending every click's modifiers to the background and deciding there: a message for each
  click on each page, for an event that matters a few times a week.
- Matching the click to the download by its link address: many downloads start somewhere else
  than the link (a redirect, a button running script, a `download` page), and the bypass would
  quietly fail on exactly those.

**Tested:** `extension/test/bypass.test.ts`, the catcher's test, the build test, and
`scripts/e2e_catch.py chrome`, whose real Alt-click (CDP input, so `isTrusted`) keeps the file
in Chrome while "take" is on. The same click without Alt fails both checks.

### D71 — When the browser keeps a download Moltrex should have had: a "!" and one line, once per reason (2026-12-04, Accepted)

**Decision:** The browser already keeps the file whenever Moltrex can't take it. The catcher
resumes the paused copy, and the right-click menu downloads the link itself (D69). Now the
extension also says why, through `notice.ts`:
- an orange **"!"** on the toolbar icon, with the reason as the icon's tooltip;
- the same words in a band at the top of the popup, which clears the "!" when opened;
- **once per reason per browser session** (`storage.session`).

The reasons, in the extension's own words:
- Moltrex isn't installed or can't be found;
- it didn't start;
- the extension and Moltrex are too far apart in version;
- something went wrong in Moltrex (`failed`, or a reason this extension doesn't know);
- Moltrex turned the link down (quoting its reason);
- a private window's link while Moltrex leaves those to the browser;
- a Moltrex too old for the right-click menu.

The user's own "no", a rule, a withdrawal and links Moltrex can't fetch are not failures, so
they say nothing.

The band is at most three lines, with the full text on hover. While it shows, the popup lists
one download fewer: measured, a three-line band pushed *Open Moltrex* to 649 px, past Chrome's
600 px popup, and with one row fewer the worst case ends at 586.

**Why:**
- A download quietly landing in the browser's folder instead of Moltrex looks like Moltrex is
  broken, and the user can't tell "not installed" from "a bug". One line says which, so they
  know what to do.
- Once per reason, because the reason doesn't change between downloads: with Moltrex missing,
  thirty downloads would mean thirty interruptions for one cause.
- The badge and the popup need no permission. A desktop notification would need
  `notifications`. Chrome warns about it at install, and on an update it disables the
  extension until the user accepts the new permission.

**Rejected:**
- Desktop notifications: the permission cost above, and they nag.
- A notice per download: noise.
- Keeping the notice until dismissed by a button: opening the popup *is* seeing it, and a
  button would take popup space for nothing.

**Tested:** `extension/test/notice.test.ts`, the catcher's and the menu's tests, and
`scripts/e2e_catch.py chrome`. That run sends a link the real app refuses
(`http:///no-host`), sees the real "!", opens the real popup, reads Moltrex's words there, and
sees the mark gone.

### D72 — Rules reach the browser at once: stay connected, catch up before judging, follow the menu switch (2026-12-04, Accepted)

Dogfooding found three changes that only took effect after restarting the browser: the
"Download link with Moltrex" switch, the bypass key and "Skip small files". The extension
judged with its cached copy of the rules (D58), and that copy only moved when a session was
open, and the session closed after five quiet minutes (D61). A change made in Moltrex's window
after that reached nobody. A change made in the options page did reach the cache, but the
right-click entry was only drawn when the browser started.

Now:
- the background's bridge has no quiet limit: once connected it stays connected while Moltrex
  runs, so the `rules` event arrives the moment something changes;
- it tries to connect, never starting Moltrex, when the browser starts or the background wakes,
  and before judging each download, so a copy that went stale while it was asleep is refreshed
  by the welcome first;
- every new copy of the rules, whoever brings it, goes through one `rules.set`, which shows or
  hides the right-click entry when `context_menu` changed.

The same round found that Firefox lists a download (`downloads.onCreated`) before it knows its
size, so "Skip small files" never applied there and every Firefox download was judged with an
unknown size, which asks. The catcher now reads the item again for up to ~0.4 s before pausing
when the size is unknown and a minimum size is set, then judges again. Chrome already knew it.

**Why:**
- A setting that needs a browser restart looks broken; the owner reported all three as bugs.
- The cost of staying connected is one helper process per browser (~22 MB measured) while
  Moltrex itself runs. That is small next to Moltrex, and it ends when Moltrex quits.
- Catching up before judging keeps decisions right even when the browser suspended the
  background (Firefox's event page, Chrome's worker) and the port went with it.

**Rejected:**
- Polling storage or the app on a timer: wakes everything for nothing, and still lags.
- Starting Moltrex just to read its rules: opening a browser must never launch the app (D61).
- Pausing first, then reading the size: a small file the rules leave would be paused and
  resumed for nothing, and might finish in between.

**Tested:** the bridge's "no quiet limit" test, the catcher's refresh test and its three
unknown-size tests, and `scripts/e2e_catch.py` in both browsers, which now checks that Moltrex
was told the file's size (it failed in Firefox before the fix).

### D73 — A new link for an expired one: back to its page, and the next click continues the file (2026-12-17, Accepted)

Signed links die after minutes or hours, and a half-finished download dies with them. When one
fails with an expired link or a sign-in wall, its card offers **Get a new link**. Moltrex opens
the page the download came from, the user clicks the link there again, and the same file goes on
from where it stopped, without the question.

- **The page** is the one the extension saw: the referrer, or, when the site cuts the referrer
  down to its front page (the default for a file on another host), the tab in front if it's of
  that same site. A link added by hand has no page, so the button says "Open in browser" and
  opens the link itself.
- **Who opens it:** the extension (`open_page`), in the same kind of browser the download came
  from, because that's the one that's signed in. If no extension opens it within 3 s, the
  desktop's browser does. A private window's page is never opened: it would land in the normal
  history. The card asks the user to do it there.
- **Recognising the file** (`browser/refresh.py`): with both sizes known they must be equal, and
  the name or the site must agree; with a size unknown, the name and the site must both agree.
  Anything else is an ordinary download. Only a download the user pressed the button for is
  ever matched.
- **The rules step aside for it.** While a link is awaited (30 minutes at most), the extension
  sends every download to Moltrex instead of applying its cached rules first. Moltrex applies the
  same rules to everything that isn't the awaited file. Private windows stay out as before.
- **The swap** (`CoreAPI.new_link`, `JobStore.relink`) replaces the link, its headers and its
  cookies in one transaction and keeps the checkpoint. The engine then resumes with its usual
  checks of size, ETag and Last-Modified.
- **A sign-in page never replaces the file.** Many sites answer an expired link with "200 OK"
  and a login page. Resuming used to take that for a changed file, and wiped what was there. A
  web page in place of a file that isn't one now counts as an expired link, and nothing is
  touched.

**Why:**
- It's the top complaint about resuming downloads started in a browser, and losing 9 of 10 GB
  to a dead link is the worst moment a download manager has.
- The user's own click is the only way that works everywhere. The new link depends on the
  site's login, buttons and timers.
- The rules had to step aside: with "Skip small files" or a Never site, the awaited click would
  stay in the browser and the refresh would fail without a word.

**Rejected:**
- Asking "is this the same file?": the size and name answer it, and a wrong guess is caught by
  the engine's own checks before any byte is joined.
- Matching every failed download, without the button: a second, deliberate download of the same
  file would vanish into an old entry.
- Loading the page in the background and looking for the link: fragile, and it clicks things the
  user didn't.
- Always trusting the tab in front as the page: it may be another site by then, so it counts only
  when it's of the referrer's site.

**Tested:** `tests/browser/test_refresh.py`, the D73 parts of `test_side.py`, `test_scheduler.py`,
`test_sqlite_store.py` and `test_window.py`, `tests/integration/test_resume_validation.py` (the
sign-in page), `extension/test/newlink.test.ts`, and `scripts/e2e_new_link.py`: in real Chrome
and real Firefox a signed link expires at 25%, once with a 403 and once with a sign-in page, the
rules are set to "leave", and the second click still completes the same file, byte for byte.

### D74 — Bad input stops at the door: one strict reader, one place that cleans names (2026-12-17, Accepted)

Phase 3's fuzz test (`tests/ipc/test_fuzz.py`) breaks every example of the protocol in one to
three places and sends the result at the parser, the real app and the host. It found, all fixed:

- a number with thousands of digits, and a huge cookie expiry, escaped the parser as a crash of
  that connection's thread; `1e999` came in as infinity;
- half a character (a lone UTF-16 surrogate) came in, and then no reply, file or database row
  holding it could be written;
- a broken address (`http://[`) made judging a download fail, and the HTTP engine's "can I take
  this link?" raised instead of saying no;
- ticking "Do the same for <site>" on a site no rule can hold (a home server called `my_nas`, an
  IPv6 address) failed the whole answer, so the download the user said yes to stayed in the
  browser.

Now:
- `ipc/framing.decode` and `ipc/protocol.parse` refuse all of it as a plain bad request, and
  `encode` writes `?` for a character it can't write, so a reply always goes out;
- **`CoreAPI.add` and `new_link` clean the file name** (`core/filenames.sanitise`), whatever the
  backend. The HTTP engine did it already, so no path ever escaped the download folder, but the
  video and torrent backends would each have had to remember;
- a rule that can't be made is logged and the answer still counts, and the tick box isn't
  offered for such a site.

**Why:** a message from the browser carries names and addresses a website chose. Checking them
once, where they come in, is the only version that stays true as backends are added.

**Rejected:**
- A fuzzing library (Hypothesis): breaking real examples with a seeded `random.Random` reaches
  every check in 5 s without a new dependency.
- Repairing bad text on the way in: a refused download goes on in the browser, which is fine; a
  quietly changed name or address isn't.

**Tested:** `MOLTREX_FUZZ=80 uv run pytest tests/ipc/test_fuzz.py` (1.6 million messages at the
parser, 128,000 at the app); with the old `decode` put back, 14 of its 15 tests failed.

### D75 — Quit never asks the windows (2026-12-18, Accepted)

Every quit (the tray's Quit, the close dialog, the window's × when set to quit, SIGTERM and
Ctrl+C) ends Qt's event loop with `QCoreApplication.exit` (`end_event_loop` in
`ui/controller.py`), no longer with `QGuiApplication.quit`. Found by the owner: Moltrex couldn't
be quit, not even by logging out's SIGTERM.

**Why:** Qt 6's `quit()` first sends every window a close request and gives up, silently, when one
refuses. Ours refuse on purpose: the main window hides in the tray or asks (D44), and the
question window (D57) answers "let the browser have it" and stays built, so it refused even
while hidden. One question from the browser was enough to make Moltrex unquittable.
Nothing is skipped: the size is saved, waiting questions go back to the browser and downloads
are checkpointed after the loop ends, in `UiSession.close` and `app.py`.

**Rejected:** a "we're quitting" flag every `onClosing` checks. It works until the next window
that forgets it.

**Tested:** `tests/ui/test_quit.py` quits for real, in a process of its own; the other tests swap
the quit for a fake, which is how this got through. With the old call put back, all 7 cases fail.

### D76 — A question that arrives while Moltrex is starting waits for the window (2026-12-18, Accepted)

Refines D65's "no window, no question". With Moltrex closed and the rules on "ask", clicking a
download started Moltrex, and the download then always stayed in the browser (found by the owner's
report; every time, in real Firefox). The browser's connection is up ~0.2 s before the window,
and with no window to ask, the catch was answered "let the browser have it" at once.

Now `AskRelay(starting=True)` keeps early questions, and asks them as the window is lent to it. If
the window can't be built, or Moltrex stops first, the browser gets them back, as before.

**Why:** the browser starts Moltrex only because of that download, so it's the one question that
must be asked. The wait is bounded by the start itself, and the browser's copy stays paused.

**Rejected:** opening the local socket only after the window is up. It also serves second
launches and links added without a question (D35, D69), which need no window.

**Tested:** `tests/test_app.py` (the real start order, over the real socket) and
`scripts/e2e_cold_start.py` (real Firefox, a real click and a real right-click, Moltrex closed).
The older browser scripts always had Moltrex running, which is how this got through.

### D77 — In Firefox, Alt+click on a link is replayed without Alt (2026-12-18, Accepted)

Extends D70. Firefox does nothing at all for Alt+click on a link (its "save link" for it is off
by default). So with the default bypass key no download started, the one-shot stayed armed for
15 s, and the *next* ordinary click was let through instead. Found by the owner, twice: the
first time (D72's round) it couldn't be reproduced, because only Chrome's Alt+click was tested,
and Chrome downloads the link by itself.

Now, in Firefox, with the key set to Alt, the content script stops a real Alt+click on a link,
arms the bypass, and sends the same click on without Alt. The page and Firefox see one ordinary
click, so redirects, new tabs, `download` links and links run by a script all work. An Alt+drag
that selected a link's words is left alone. Shift and Ctrl+Alt already did something in Firefox,
and Chromium is unchanged.

**Why not:**
- `downloads.download()` on the link's address: it loses the page as referrer, the container, and
  every link that a script handles.
- Another default key in Firefox: the owner picked Alt, and Shift opens a window each time.
- Disarming on the next click without the key: a message for every click on every page.

**Tested:** `scripts/e2e_bypass_key.py` (real Firefox, 18 clicks on three kinds of link, each
answered right), and `extension/test/bypass.test.ts`. The content script grew to 2.1 KB; its
limit in the build test is now 2.5 KB.
