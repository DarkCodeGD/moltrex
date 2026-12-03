# Moltrex browser extension

Hands the browser's downloads to the Moltrex app (Phase 3). One TypeScript codebase, Manifest
V3, built for two families: **Firefox** (an event page, Gecko id `moltrex@darkcodegd.github.io`)
and **Chromium** (a service worker, id `bphpahopimfacbhifdijipgaecfbohae` from the public key
in `chromium-dev-key.txt`), the latter shared by Chrome, Chromium, Brave, Edge and Vivaldi (D61).

It talks to Moltrex only through native messaging: the browser starts `moltrex-nmhost`, which
relays to the app's socket ([docs/PROTOCOL.md](../docs/PROTOCOL.md)). Moltrex registers the
host with every browser that has run on the account each time it starts (D60).

## Working on it

Node 22 or newer. No browser account and no store needed.

```bash
npm ci                 # the locked packages; install scripts stay off (allowScripts)
npm run dev:firefox    # Firefox, throwaway profile, reloads on every save
npm run dev:chrome     # first Chromium browser found, or MOLTREX_CHROMIUM=brave-browser
npm test               # types (tsc), unit tests (vitest), Firefox's linter on the build
npm run build          # release builds in dist/firefox and dist/chromium
```

Start Moltrex at least once after a browser's first run, so it can register itself with that
browser. Dev builds log `Moltrex dev: connected to Moltrex …` (or why not) in the background's
console at startup: Firefox's Browser Console, or the service worker's DevTools from
`chrome://extensions` in Chromium. That probe never starts Moltrex, and release builds don't
contain it. Extra options go to `web-ext run`: `npm run dev:firefox -- --arg=--headless`.

`dev:chrome` keeps its profile in `.dev-profiles/<browser>` (ignored by git), so sign-ins
you make there for testing survive restarts. Google Chrome reads the host's manifest from the
profile folder, so the script copies Moltrex's manifest in on every run (D62). Chrome stable
ignores `--load-extension`; web-ext loads the extension over the DevTools protocol instead.

**End to end, with real browsers** (from the repo root): `uv run python scripts/e2e_catch.py
chrome` or `firefox`. It runs Moltrex and the browser in a throwaway home folder, logs in to a
local site and checks that a download behind that login lands in Moltrex, with the cookie, and
leaves the browser. About 20 s per browser.

## What it asks for, and why

| Permission | Why |
|---|---|
| `nativeMessaging` | The line to Moltrex (D59). |
| `downloads` | See a download start, pause it while Moltrex asks, then resume it or cancel and erase it (D57). |
| `cookies` + all sites | Read the cookies the browser would send to *that download's* address, so a download behind a login works in Moltrex (D56). Never any others. |
| `storage` | The cached rules, so a woken background decides at once (D58), and which downloads it paused (D65). |

To load a build by hand: Firefox `about:debugging` → This Firefox → Load Temporary Add-on →
`dist/firefox/manifest.json`; Chromium `chrome://extensions` → Developer mode → Load unpacked
→ `dist/chromium`.

## Layout

| Path | What |
|---|---|
| `src/background.ts` | The entry point: the one `Bridge`, the `Catcher` given the real browser APIs, the cached rules (`storage.local`), the downloads it paused (`storage.session`), and the dev probe. |
| `src/catcher.ts` | Catching (D57, D65): judge with the cached rules, pause, send `catch` with the download's own cookies, then cancel and erase or resume; `withdraw` when the user cancels in the browser; resume at start whatever an earlier run left paused. |
| `src/rules.ts` | The rules' verdict, in the app's order (PROTOCOL.md "How the rules decide"), and the check on rules the app sends. |
| `src/bridge.ts` | The line to Moltrex: a port opened on demand, hello/welcome, replies matched by id in any order, events and the app's requests routed, closed after five quiet minutes. |
| `src/protocol.ts` | The protocol's constants and the runtime checks on what the app sends. |
| `identity.json` | The host's name and the extension ids. `tests/platform/test_native_messaging.py` keeps the app's copy in step. |
| `manifest.json` | The manifest both builds share; `scripts/build.mjs` adds each family's part. |
| `scripts/` | `build.mjs` (esbuild, both targets, `--dev`) and `dev.mjs` (the dev loop). |
| `test/` | vitest: the bridge against a fake port and clock, the catcher against fake browser APIs, the shared rule cases (`../docs/protocol-rules-cases.json`, which the app's tests run too), the two builds' manifests and permissions. |
