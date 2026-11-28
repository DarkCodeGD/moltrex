# Spike: native messaging (Phase 0)

**Question:** can each browser on the target machine talk to a running Moltrex app through
native messaging (D6)?

**Shape** (the same as the real design): extension → `host.py` (started by the browser, reads
length-prefixed JSON on stdin) → Unix socket in `$XDG_RUNTIME_DIR` → `listener.py` (stand-in for
the app) → reply back to the extension.

**Run it:** `./run-spike.sh`. It's headless, uses throwaway profiles and a throwaway HOME, and
never touches your real browser profiles. Set `KEEP=1` to keep the logs.

## Results (2026-11-28, Fedora 44 KDE Plasma, Wayland)

| Browser | Install | Result |
| --- | --- | --- |
| Firefox 161 | .rpm | ✅ round trip |
| Brave 1.100 (Chromium 158) | .rpm | ✅ round trip |
| Snap browsers | n/a on Fedora | not tested: Phase 10 (Ubuntu) |
| Flatpak browsers | none installed | not tested: Phase 10 (D18) |

## Findings the real installer (Phase 3) must respect

1. **Firefox still reads `~/.mozilla/native-messaging-hosts`, even on the new XDG layout**
   (`~/.config/mozilla/firefox`). `~/.config/mozilla/native-messaging-hosts` is ignored
   ("No such native application"). This is the open Mozilla bug 2005167.
2. **Creating `~/.mozilla/native-messaging-hosts` does not flip Firefox back to the legacy profile
   dir.** Tested on a throwaway HOME: the XDG profile stayed in use, and no `~/.mozilla/firefox`
   was created. Never create `~/.mozilla/firefox` itself.
3. **Chromium browsers read user-level hosts from a fixed `~/.config/<vendor>/NativeMessagingHosts`**
   (Brave: `BraveSoftware/Brave-Browser`), *not* from `--user-data-dir`. Each Chromium browser
   needs its own copy of the manifest.
4. **A pinned manifest `key` gives a stable Chromium extension ID**
   (`pbfbklcccllandnifkacgpnfncilpkfn` here), so `allowed_origins` keeps matching across reloads.
   Firefox uses the Gecko `id`. The real extension gets its own key in Phase 3 (private key kept
   out of git).
5. **One MV3 manifest works in both browsers** with `"background": {"service_worker": …,
   "scripts": […]}`: Chromium uses the service worker, Firefox uses the scripts.
6. The browser passes the caller to the host as argv: Firefox gives the manifest path and the
   extension id, Chromium gives `chrome-extension://<id>/`. The host should check this
   (golden rule 5).
7. Chromium's singleton socket fails when `TMPDIR` is a long path (over 108 chars): "Socket path
   too long". Keep Moltrex's own socket path short too: `$XDG_RUNTIME_DIR/moltrex/…`.
