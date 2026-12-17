# The browser protocol, version 1

How the browser extension, the native-messaging host (`moltrex-nmhost`) and the Moltrex app talk
to each other (D6, D35, D57, D58, D59). **This is a contract.** Once the extensions are in the
stores (Phase 10), the extension in someone's browser and the Moltrex from their distro update
on different days, so v1 may only change in the ways "Changing it" allows.

Three files must agree, and a test (`tests/ipc/test_protocol_doc.py`) checks that they do:
this document (every JSON example below), the JSON Schema next to it
([`protocol.schema.json`](protocol.schema.json)), and the parser in
`src/moltrex/ipc/protocol.py`.

## The path

```
 browser extension ──native messaging (stdin/stdout)──► moltrex-nmhost ──Unix socket (D35)──► Moltrex
  (one per browser)  ◄──────────────────────────────── (one per port) ◄─────────────────────  (one)
```

- The **browser** starts `moltrex-nmhost` when the extension opens a port
  (`runtime.connectNative`), and stops it when the port closes. The host can't be the app
  itself: the browser starts a fresh process per port (D6).
- The **host** relays frames both ways between the browser and the app's local socket
  (`$XDG_RUNTIME_DIR/moltrex/moltrex.sock`, D35). It checks the framing and the envelope, and
  starts Moltrex when a catch needs it. It doesn't interpret messages: the app checks
  everything.
- The **app** serves the same socket a second launch (`moltrex <url>`) uses (D35). A
  connection that opens with `hello` becomes a **session**, which stays open and carries
  messages both ways.

## Framing

The same framing on both legs, so the host passes frames through untouched (D35):

- a 4-byte **little-endian** length, then that many bytes of **UTF-8 JSON**, one object per
  frame;
- **at most 1 MiB** (1,048,576 bytes) per message, both ways. Chrome caps host → browser messages
  at 1 MB, and one cap for everything keeps one rule. A bigger length is refused before its
  body is read;
- **strict JSON:** no `NaN` or `Infinity`, no duplicate keys, and the top level is an object.

A frame that breaks these rules gets one `error` reply, and then the connection is closed: after a
broken frame the stream can't be trusted.

## The envelope

Every message is an object with these fields, and only `v` and `type` are always present:

| Field | Type | Meaning |
|---|---|---|
| `v` | integer | The protocol's major version: `1`. A session uses the version `hello` agreed on. |
| `type` | string, ≤ 64 characters | What the message is. |
| `id` | integer, 1 to 2⁵³−1 | Set on a **request**: the sender expects exactly one reply. Each side numbers its own requests, and never reuses an id within one connection. |
| `re` | integer | Set on a **reply**: the `id` it answers. |

A message with neither `id` nor `re` is an **event**: nobody replies to it.

Replies may come **in any order**. A `catch` waits while the user decides, maybe for minutes, and
other requests are answered meanwhile. That's why requests carry ids. The second-launch
requests (`ping`, `show`, `open`) may leave `id` out, as D35's clients do. Then they're answered
in order, with no `re`.

**Everything on the wire is untrusted** (golden rule 5). Unknown fields are ignored, and every
known field is checked. A request that fails a check gets an `error` reply, and the session
carries on. Beyond strict JSON, three things are refused anywhere: a key given twice, a number
too large to hold (`1e999`, thousands of digits), and text with half a character in it (a lone
UTF-16 surrogate, `"\ud83d"`). `tests/ipc/test_fuzz.py` sends thousands of broken messages at the
parser, the host and the app.

## A session

```
extension                          host                                app
    │ hello {start}  ──────────────► │ (starts Moltrex if asked and needed) │
    │                                │ ───────────────── hello ──────────► │
    │ ◄─────────────────────────────────────────── welcome {rules, features}
    │ catch ───────────────────────────────────────────────────────────► │ asks the user (D57)
    │ get_status ──────────────────────────────────────────────────────► │
    │ ◄───────────────────────────────────────────────────────── status    │
    │ ◄───────────────────────────────────────────────────────── caught    │ (minutes later)
    │ ◄───────────────────────────────────────────────────────── rules     │ (an event: they changed)
    │ ◄───────────────────────────────────────────────────────── open_page │ (a request from the app)
    │ page_opened ─────────────────────────────────────────────────────► │
```

### Connecting, and starting Moltrex

The extension connects when the browser starts or its background wakes, and again whenever it
needs Moltrex and has no session: a download, the right-click menu, the toolbar popup, the
options page. It sends `hello` first, and nothing else until the `welcome` comes back.

`hello`'s `start` says whether the host may **start Moltrex** if it isn't running.

- **`true`:** the user just did something that needs Moltrex: a catch, the right-click menu,
  *Start Moltrex* or *Open Moltrex*. The host runs `moltrex --background`, which waits in the
  tray, waits up to 10 s for the socket, and forwards the `hello`.
- **`false`:** connecting ahead of need (D72), or the toolbar popup or the options page only
  looking. With no Moltrex, the host replies with an `error` whose `code` is `not_running`, then exits. The popup and the options
  page then say "Moltrex isn't running" and offer *Start Moltrex*.

So a browser starting up never launches Moltrex, and a download never slips past it because
Moltrex wasn't running yet.

### Staying alive, and not

Each browser keeps an extension's background code alive differently. Chrome keeps an MV3 service
worker alive while a native port is open (Chrome 105+), while Firefox runs MV3 background
scripts as an event page. **Correctness never depends on a connection staying open:**

- every `welcome` carries the current rules and their revision (`rev`), so a reconnect is
  always up to date;
- once connected, the extension keeps the port open for as long as Moltrex runs, so a rule
  changed in Moltrex's window reaches the browser at once (D72; the helper costs ~22 MB). It
  never starts Moltrex to connect: it tries when the browser starts or the background wakes,
  and before judging each download, with `start: false`;
- the app never queues messages for an extension that isn't connected. While no session is
  open, an expired-link refresh opens the page in the desktop's own browser, and the catch that
  follows still finds its download (see `open_page`).

A session ends when either side closes it. The browser closes the port; the host then exits,
which closes the socket. Or Moltrex quits, and the host exits, which closes the port. The
extension sees `onDisconnect`, answers any pending catch with "let the browser have it" (it
resumes the browser's copy), and reconnects when it next needs to.

## Messages

| Type | Direction | Kind | Reply | Feature |
|---|---|---|---|---|
| `hello` | extension → app | request | `welcome` | always |
| `catch` | extension → app | request | `caught` | `catch` |
| `withdraw` | extension → app | event | none | `catch` |
| `add` | extension → app | request | `added` | `add` |
| `get_rules` | extension → app | request | `rules` | `rules` |
| `set_rules` | extension → app | request | `rules` | `rules` |
| `rules` | app → extension | event or reply | none | `rules` |
| `get_status` | extension → app | request | `status` | `status` |
| `show` | extension or second launch → app | request | `shown` | always |
| `ping` | anyone → app | request | `pong` | always |
| `open` | second launch → app | request | `opened` | always |
| `open_page` | app → extension | request | `page_opened` | `open_page` (the extension's) |
| `error` | any | reply | none | always |

A sender uses a message from the Feature column only if the other side listed that feature in
`hello` or `welcome`.

### `hello` → `welcome`

The first message of a session.

```json
{"v": 1, "type": "hello", "id": 1, "accepts": [1], "client": "moltrex-extension",
 "client_version": "0.1.0", "browser": "firefox", "features": ["open_page"], "start": false}
```

- `accepts`: every major version the extension speaks (1 to 16 of them). The app picks the
  highest one it speaks too.
- `client`: `"moltrex-extension"`. `client_version`: its version, ≤ 64 characters, for logs
  and bug reports.
- `browser`: `"firefox"` or `"chromium"` (Chrome, Brave, Edge, Vivaldi and Chromium share
  one build). Another value is kept for logs as `"other"`.
- `features`: what the extension can receive. In v1 that's only `open_page`.
- `start`: may the host start Moltrex (see above)? Missing means `false`.

```json
{"v": 1, "type": "welcome", "re": 1, "protocol": 1, "app_version": "0.1.0",
 "features": ["catch", "add", "rules", "status"],
 "rules": {"rev": 7, "when": "ask", "min_size": 1048576, "skip_types": ["pdf", "ics", "json"],
           "sites": [{"site": "lumen-linux.example", "mode": "always"},
                     {"site": "bank.example", "mode": "never"}],
           "bypass_key": "alt", "context_menu": true, "private_windows": false}}
```

`hello` is the one message whose shape never changes in any version: `v`, `type`, `id` and
`accepts`. That way a v1 app can still read a v2 extension's hello and turn it away politely:

```json
{"v": 1, "type": "error", "re": 1, "code": "version", "accepts": [1],
 "message": "This Moltrex speaks protocol version 1; the extension needs 2. Update Moltrex."}
```

### `catch` → `caught`, and `withdraw`

The browser started a download that the extension's cached rules want for Moltrex. The
extension **pauses** the browser's copy, then sends `catch`, then waits (D57).

```json
{"v": 1, "type": "catch", "id": 2, "download": {
  "url": "https://lumen-linux.example/get/Lumen-KDE-Live-x86_64-44.iso",
  "final_url": "https://mirror.lumen-linux.example/44/Lumen-KDE-Live-x86_64-44.iso",
  "referrer": "https://lumen-linux.example/download",
  "page_url": "https://lumen-linux.example/download",
  "filename": "Lumen-KDE-Live-x86_64-44.iso", "mime": "application/x-iso9660-image",
  "size": 2400000000, "private": false,
  "cookies": [{"name": "session", "value": "c2Vzc2lvbi1zZWNyZXQ", "domain": "lumen-linux.example",
               "path": "/", "secure": true, "http_only": true, "host_only": true,
               "expires": 1798761600}],
  "headers": {"user-agent": "Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0",
              "accept-language": "en-GB,en;q=0.8"}}}
```

The app checks the download against the rules too: it owns them (D58), and the extension's
copy may be a moment old. Then it asks the user, takes the download without asking, or
declines:

```json
{"v": 1, "type": "caught", "re": 2, "decision": "moltrex", "job": "4f9d2c1e8a7b4e6f9c3d2b1a0e9f8d7c",
 "rules_rev": 7}
```

```json
{"v": 1, "type": "caught", "re": 2, "decision": "browser", "reason": "user", "rules_rev": 8}
```

- `decision`: `"moltrex"` means the extension cancels the browser's copy and erases it from the
  browser's download list. `"browser"` means it resumes the browser's copy.
- `job`: the new download's id in Moltrex, when the decision is `"moltrex"`.
- `reason`, when the decision is `"browser"`: `user` (they said no), `rule` (a rule leaves it to
  the browser), `unsupported` (Moltrex can't fetch that kind of link), `withdrawn` (see below)
  or `failed` (something went wrong; the log has it). **Treat any other value as `failed`.**
- `rules_rev`: the rules' revision now. A different one from the cached copy means the
  extension sends `get_rules`.

If the user cancels the download in the browser while Moltrex is asking, the extension sends:

```json
{"v": 1, "type": "withdraw", "catch": 2}
```

The app closes the question and still answers the catch, with `decision: "browser"` and
`reason: "withdrawn"`. A `withdraw` for a catch that was already answered is ignored.

**Downloads that stay in the browser in v1:** ones the extension saw start as a POST request
(the extension watches requests to tell), `blob:` and `data:` links, and downloads from
private windows unless `private_windows` is on. Moltrex can't fetch the first two again, and
the last is the user's choice.

### `add` → `added`

The user sent links on purpose: *Download link with Moltrex* in the right-click menu, or
several selected links. Moltrex adds them without asking.

```json
{"v": 1, "type": "add", "id": 3, "downloads": [
  {"url": "https://lumen-linux.example/get/SHA256SUMS", "referrer": "https://lumen-linux.example/download",
   "page_url": "https://lumen-linux.example/download", "private": false, "cookies": [], "headers": {}}]}
```

```json
{"v": 1, "type": "added", "re": 3, "added": ["0c1d2e3f4a5b6c7d8e9f0a1b2c3d4e5f"], "failed": []}
```

`downloads` holds 1 to 1000 descriptors. `failed` lists `{"url", "message"}` for each one Moltrex
turned down, with the reason in plain words, the same as `opened`.

No catching rule applies: the user chose Moltrex for these links. The one exception is privacy.
While `private_windows` is off, a descriptor with `private: true` is turned down in `failed`.
An extension doesn't send one then anyway, and never reads that window's cookies for it (D69).
When Moltrex turns a link down or can't be reached, the extension lets the browser download it,
so the click still ends in a download.

### `get_rules`, `set_rules` → `rules`

The options page and the toolbar popup read and change the rules **through the app**, which
saves them in `settings.toml` (D58).

```json
{"v": 1, "type": "get_rules", "id": 4}
```

```json
{"v": 1, "type": "set_rules", "id": 5, "changes": {"when": "take", "sites": [
  {"site": "lumen-linux.example", "mode": "always"}]}}
```

Each key in `changes` replaces that rule whole (`sites` is replaced as a list). The reply is the
complete rules after the change:

```json
{"v": 1, "type": "rules", "re": 5, "rules": {"rev": 8, "when": "take", "min_size": 1048576,
 "skip_types": ["pdf", "ics", "json"], "sites": [{"site": "lumen-linux.example", "mode": "always"}],
 "bypass_key": "alt", "context_menu": true, "private_windows": false}}
```

A change the app refuses gets an `error` with `code: "invalid"`, the `field` that broke a rule,
and the reason in plain words. Nothing in that request is saved. When the rules change some
other way (Settings → Browser, another browser's extension, "Do the same for this site"),
the app sends every open session the same `rules` message **as an event**, with no `re`.

**The rules object** (all fields are always present in what the app sends):

| Field | Type | Meaning |
|---|---|---|
| `rev` | integer ≥ 0 | Goes up by one on every change. It counts from when Moltrex started: compare it for equality, never order. Every `welcome` carries the rules, and Moltrex quitting ends every session, so a fresh count can't leave a stale copy behind. |
| `when` | `"ask"`, `"take"`, `"leave"` | When a download starts: ask, download with Moltrex without asking, or leave it to the browser (only the right-click menu sends to Moltrex). |
| `min_size` | integer ≥ 0, bytes | Smaller downloads stay in the browser. `0` sends everything. A download of unknown size counts as big enough. |
| `skip_types` | ≤ 200 strings | File extensions left to the browser, lower case, without the dot. |
| `sites` | ≤ 2000 `{"site", "mode"}` | `mode` is `"always"` or `"never"`. A site covers its subdomains; the longest match wins. |
| `bypass_key` | `"alt"`, `"shift"`, `"ctrl+alt"`, `"none"` | Held during the click, the browser keeps that one download. |
| `context_menu` | boolean | Show *Download link with Moltrex* on links. |
| `private_windows` | boolean | Catch downloads in private windows. Off by default. |

**How the rules decide** (D65). The extension judges with its copy, and the app judges each
`catch` again with the current rules, in this order. The first step that applies decides:

1. From a private window while `private_windows` is off: the browser keeps it.
2. The **site**'s rule. The site is the host of `page_url`, else of `referrer`, else of
   `url`, without a leading `www.`. A rule covers its site and its subdomains, the longest
   listed site that covers it wins, and the same site in both lists counts as `never`.
   `never`: the browser keeps it. `always`: Moltrex takes it without asking.
3. `when` is `"leave"`: the browser keeps it.
4. The file type (the last extension of `filename`, else of the last path segment of
   `final_url` or `url`, lower case) is in `skip_types`: the browser keeps it.
5. `size` is known and under `min_size`: the browser keeps it.
6. `when` is `"take"`: Moltrex takes it; otherwise Moltrex asks.

`docs/protocol-rules-cases.json` holds the cases both sides' tests run.

### `get_status` → `status`

What the toolbar popup shows. It asks about once a second while it's open.

```json
{"v": 1, "type": "get_status", "id": 6}
```

```json
{"v": 1, "type": "status", "re": 6, "speed": 25690000, "downloads": [
  {"id": "4f9d2c1e8a7b4e6f9c3d2b1a0e9f8d7c", "name": "Lumen-KDE-Live-x86_64-44.iso",
   "state": "downloading", "done": 1008000000, "total": 2400000000, "speed": 19300000, "eta": 72},
  {"id": "9e8d7c6b5a4f3e2d1c0b9a8f7e6d5c4b", "name": "Qwen3-14B-Q4_K_M.gguf",
   "state": "waiting", "done": 0, "total": null, "speed": 0, "eta": null}]}
```

`speed` is the total in bytes per second. `downloads` holds at most 20: the ones running, then
the ones waiting, in queue order. `state` is `downloading`, `waiting`, `paused`, `failed` or
`done`. The app may add states later (verifying, in Phase 4), so **show an unknown state as
plain text** rather than refusing it. `total` and `eta` (seconds) are `null` when unknown.

### `show`, `ping`, `open`

D35's requests, unchanged. In a session they carry an `id`:

```json
{"v": 1, "type": "show", "id": 7}
```

```json
{"v": 1, "type": "shown", "re": 7}
```

```json
{"v": 1, "type": "ping", "id": 8}
```

```json
{"v": 1, "type": "pong", "re": 8, "app": "moltrex", "version": "0.1.0"}
```

`open` (`{"urls": [...]}` → `opened`) is for a second launch. The extension uses `add`, which
carries cookies and the referrer. `show` takes an optional `activation_token` (D35); the
extension has none to give.

### `open_page` → `page_opened`

The app asks the extension to open a page in a new tab. Its one use in v1 is the expired-link
refresh: a signed link ran out, so Moltrex opens the page the download came from. When the user
clicks the link again, the `catch` (or `add`) that follows is matched to the waiting download by
the app (D73). The question isn't shown again, the answer is `moltrex` with that same `job`, and
the same file resumes.

```json
{"v": 1, "type": "open_page", "id": 1, "url": "https://lumen-linux.example/download",
 "job": "4f9d2c1e8a7b4e6f9c3d2b1a0e9f8d7c"}
```

```json
{"v": 1, "type": "page_opened", "re": 1, "ok": true}
```

The extension opens only `http:` and `https:` pages, in a new tab of the last focused normal
window, never a private one. It replies `"ok": false` for anything else.

For 30 minutes, or until a reply names that `job`, the extension sends **every** download as a
`catch`, also one its cached rules would leave to the browser: only the app can tell whether it's
the file it waits for. The app judges all others by the same rules, so they end up where they
always would. Private windows stay out while `private_windows` is off.

### `error`

```json
{"v": 1, "type": "error", "re": 5, "code": "invalid", "field": "min_size",
 "message": "Must be a whole number of bytes, 0 or more."}
```

| `code` | When |
|---|---|
| `bad_request` | A message failed a check, or a frame was broken (then `re` is missing, and the connection closes). |
| `unsupported` | A message type the receiver doesn't know. |
| `version` | No common protocol version; `accepts` lists the receiver's. |
| `invalid` | `set_rules` broke a rule; `field` names it. |
| `not_running` | (from the host) Moltrex isn't running, and `hello` didn't ask to start it. |
| `unreachable` | (from the host) Moltrex didn't answer within 10 s of starting it, or the caller isn't one of Moltrex's extensions. |
| `failed` | The receiver tried and couldn't; the log has the details. |

**Treat an unknown `code` as `failed`.** `message` is plain words, safe to show; it never holds a
cookie, a header or a password (golden rule 4).

## The download descriptor

What `catch` and `add` carry for each download:

| Field | Type | Meaning |
|---|---|---|
| `url` | string, ≤ 64 KiB | The link as the download started (before redirects; in Chromium, maybe the page whose meta refresh led to it). Required. |
| `final_url` | string or null, ≤ 64 KiB | Where it ended up after redirects, if the browser knows. This is what Moltrex downloads (D65). |
| `referrer` | string or null | The page that linked to it, sent as `Referer`. |
| `page_url` | string or null | The tab's page, kept for the expired-link refresh. |
| `filename` | string or null, ≤ 1024 | The browser's suggested name. Untrusted: Moltrex cleans it (D29). |
| `mime` | string or null, ≤ 255 | The type the server sent. |
| `size` | integer from 0 to 2⁵³ - 1, or null | Bytes, if the browser knows. |
| `private` | boolean | From a private window. |
| `cookies` | ≤ 1000 cookies | See below. |
| `headers` | object | See below. |

### What may cross: cookies and headers (golden rule 4)

- **Cookies:** the extension sends only the cookies the browser would send to `url` or
  `final_url` (`cookies.getAll` with that URL and the tab's cookie store). Each one is
  `{"name", "value", "domain", "path", "secure", "http_only", "host_only", "expires"}`, where
  `expires` is Unix seconds or `null` for a session cookie. Names and values are ≤ 8 KiB.
- **The app checks them again** and keeps a cookie only if its `domain` domain-matches the host
  of `url` or `final_url` (RFC 6265 §5.1.3). Any other cookie is dropped, and only a count
  goes in the log. From there the HTTP engine scopes them per redirect hop (D24). They're saved
  with the download and deleted when it ends (D56).
- **Headers:** an object of lower-case names to strings (≤ 1024 characters). v1 takes
  `user-agent` and `accept-language`. Any other name is ignored, not refused, so a later
  extension can send more without breaking an older app. `Authorization`, `Cookie` and
  `Proxy-*` are never sent this way.
- Nothing from a message ever reaches a shell, a file path unchecked, or the environment (the
  one exception is D35's activation token, checked character by character).

## The host stub, `moltrex-nmhost`

- **Installed** with Moltrex as its own console script. Its manifest name is
  `io.github.darkcodegd.moltrex`. Moltrex writes each browser's manifest at every start
  (`platform/native_messaging.py`, D18, D60), and only for browsers that have run on the
  account.
- **Checks its caller.** Firefox passes the manifest's path and the extension id; Chromium
  browsers pass `chrome-extension://<id>/`. Any other caller gets
  `error`/`unreachable` and the host exits. The manifests' `allowed_origins` and
  `allowed_extensions` already say the same thing, so this is a second lock.
- **Relays** frames both ways on two threads, checking the framing and the envelope (`v` an
  integer, `type` a short string, `id` and `re` integers if present) in each direction. It
  never reads further into a message: the app is the one place that does.
- **stdout is the protocol.** Nothing else may ever print there, or the framing breaks. The host
  logs to Moltrex's log folder through the same scrubbing formatter (golden rule 4), and it
  never logs message bodies.
- **Exits** when the browser closes stdin or the app closes the socket, so the other side sees
  the session end. When Moltrex quits cleanly it ends every session itself.
- **Two at once:** if two browsers' hosts start Moltrex at the same moment, the
  `moltrex --background` that loses the instance lock only pings the winner, so the window
  stays in the tray.

## Changing it

**Allowed within v1** (no version change):

- a new **optional** field, which older receivers ignore;
- a new message type, behind a new feature name in `hello` or `welcome`;
- a new value in a field documented as open (`reason`, `state`, `code`, the headers' names),
  each with its stated fallback.

**Everything else is v2:** removing or renaming a field, changing a field's type or meaning, a
new required field, or a new value in a closed field (`decision`, `when`, `mode`,
`bypass_key`). For v2:

- the extension keeps speaking v1 next to v2, because a distro's Moltrex may be a year
  behind the store's extension. A new Moltrex keeps accepting v1 for **at least two
  releases** after v2 ships;
- with no common version, the side that's behind is named in the `version` error, and the
  extension says it once in its popup ("Update Moltrex to keep downloading with it"). The browser
  goes on downloading normally.

## Why it's shaped like this

D59 has the reasons and the alternatives turned down. In short: one socket and one framing for
everything (D35); ids because a question can take minutes; feature names so additions never
need a version bump; the app as the only full validator, so the rules about what's safe live in
one place; and a connection that only ever joins a running Moltrex unless the user did something
that needs it, so opening a browser never starts the app (D72).
