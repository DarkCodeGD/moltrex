# Dogfooding Moltrex

Tests prove what we thought of. Only real browsing finds the rest. From Phase 3 on, the owner
uses Moltrex for everyday downloads, run straight from this checkout. Each round starts with the
bugs found this way, before any new item (ROADMAP.md, Phase 3).

## Set it up once

**Updating after a round:** pull, then `uv sync`. For Firefox, sign again and open the new
`.xpi` (step 2's "To update"). For Chrome and Brave, rebuild (step 3) and press **Reload** on
Moltrex in `chrome://extensions` or `brave://extensions`. Then quit Moltrex from the tray and
start it again: a running one is still the old one.

**Before handing a round over**, the real-browser tests (headless, in throwaway profiles):
`scripts/e2e_cold_start.py` (Moltrex closed) and `e2e_bypass_key.py`, both Firefox only, and
`e2e_catch.py`, `e2e_new_link.py` and `e2e_restart.py`, each with `firefox`, `brave` and `chrome`.

### 1. The app

```sh
uv sync                                         # the project's Python, in .venv
uv run python scripts/install_dev_launcher.py   # "Moltrex (dev)" in the app menu
```

Start **Moltrex (dev)** from the menu. Every time it starts, it tells each browser that has run on
this account where to find it: Firefox, Chrome, Brave, Chromium, Edge and Vivaldi. If you install
a browser later, run it once, then start Moltrex again.

Then, in Moltrex: **Settings → Start Moltrex when I log in**. After that, it starts in the tray
at every login, so it's there when the browser asks. The launcher and the login entry both run
this checkout's `.venv`. After `git pull`, quit Moltrex from the tray and start it again.

To take the menu entry out again: `uv run python scripts/install_dev_launcher.py --remove`.

### 2. Firefox: a signed, unlisted add-on

`npm run dev:firefox` loads the extension into a throwaway profile, and it's gone when that
Firefox closes. For your everyday Firefox, sign the add-on on AMO as **unlisted**. That's free,
the add-on isn't published, and it stays installed across restarts.

1. Sign the current commit (commit your changes first; the script refuses otherwise):

   ```sh
   cd extension
   npm ci
   npm run sign:firefox
   ```

   **The first time**, it asks for your Mozilla API keys. Open
   <https://addons.mozilla.org/developers/addon/api/key/>, log in with your Firefox account, and
   click **Generate new credentials**. Paste the **JWT issuer** (it starts with `user:`) when
   asked, then the **JWT secret** (it stays hidden while you paste), and answer **Y** to remember
   them. They're saved in a file only your account can read, outside this folder, and it never
   asks again. After a reset of the laptop it asks once more: generate a new pair and paste
   that. If Mozilla ever says the keys are invalid, run `npm run sign:firefox -- --new-keys`.

   The script builds the release build as version `0.1.0.<commit count>`, because AMO signs each
   version only once. It uploads the source too, since the background script is bundled, and
   waits for the automatic check. That usually takes a minute or two.
2. In Firefox, go to `about:addons`, click the ⚙️ gear → **Install Add-on From File…**, and pick
   the newest `.xpi` in `extension/web-ext-artifacts/`. Click **Add**.

**To update:** run `npm run sign:firefox` again after new commits and install the new `.xpi`
the same way. An add-on installed from a file doesn't update itself.

### 3. Chrome, Brave and other Chromium browsers: loaded unpacked

```sh
cd extension && npm ci && npm run build
```

Open `chrome://extensions` (or `brave://extensions`), turn on **Developer mode**, click **Load
unpacked** and pick `extension/dist/chromium`. It stays loaded across restarts. Its id is fixed
by the key in `extension/chromium-dev-key.txt`, so it matches what Moltrex registered.

**To update:** run `npm run build` again, then click the extension's ↻ (reload) button. Note that
`npm run dev:chrome` also writes `dist/chromium` (a dev build), so run `npm run build` after a
dev session. Chrome may warn about developer-mode extensions at startup. That's expected.

## How it behaves today

- When a download starts, Moltrex asks **"Download with Moltrex?"**. Enter downloads with
  Moltrex. "Let the browser download it", Esc or the window's × lets the browser have it.
- Ticking **"Do the same for <site> from now on"** and pressing a button saves a rule for that
  site. Esc and × never save a rule (D64).
- Files under 1 MiB, and `pdf`, `ics` and `json` files, stay in the browser, so test with
  something bigger.
- The toolbar button opens the popup: is Moltrex connected, the **Catch downloads** switch,
  this site's **Ask · Always · Never**, what's downloading, and **Rules…** for the options
  page, where every rule can change. Both save into Moltrex, so every browser follows them.
- **Settings → Browser** in Moltrex's own window has the same rules, and **Check browser
  connection** there lists each browser on this account: Connected now, Set up just now, or
  Ready. It also fixes any browser that couldn't reach Moltrex.
- **Right-click a link → "Download link with Moltrex"** sends that one link to Moltrex, whatever
  the rules say. In a private window it stays in the browser unless private windows are on.
- **Hold Alt while clicking** a download link, and the browser keeps that one download.
  (Settings → Browser can make it Shift, Ctrl + Alt, or no key.)
- **When the browser keeps a download Moltrex should have had** (Moltrex not installed, not
  starting, a problem in Moltrex), the extension's icon gets an orange **!**. Open the popup to
  read why. Each reason is said once per browser session.
- Underneath, the rules live in `~/.config/moltrex/settings.toml`, section `[browser]`:

  ```toml
  [browser]
  when = "ask"           # ask | take (no question) | leave (browser keeps everything)
  min_size_kib = 1024    # smaller downloads stay in the browser
  skip_types = "pdf ics json"
  always_sites = ""      # sites you said "Do the same" + Moltrex for, space-separated
  never_sites = ""       # sites you said "Do the same" + browser for; these win
  ```

  To undo a "Do the same" rule, pick **Ask** for that site in the popup, or remove it under
  **Sites** on the options page.

## What to try

Use it as your only download manager, and push on these in particular:

- [ ] An everyday file from a link (a Linux ISO, a release from GitHub, a video file)
- [ ] Something behind a login: a private GitHub release, a file from your email or a cloud
      drive, a forum attachment. It should arrive as the real file, not a login page.
- [ ] A link that opens a page first and then starts the download (mirrors, "your download will
      start in 5 seconds")
- [ ] A download that comes from a form or a button rather than a plain link
- [ ] Several at once: start five or six, and check that the questions queue up ("N more
      waiting") and the downloads respect the "at the same time" limit
- [ ] Pause, resume, and close Moltrex mid-download, then start it again
- [ ] Pull the network cable (or turn Wi-Fi off) mid-download, then plug it back in
- [ ] Reboot with a download half done. It should come back and carry on.
- [ ] "Do the same for <site>" with each button, then download from that site again
- [ ] Moltrex not running: the browser should simply download as it always did
- [ ] The popup on a site, then on a page that isn't a website; the options page with Moltrex
      quit (it should say so and offer to start it)
- [ ] Settings → Browser: change a rule there, then open the extension's options page. It should
      show the same. Press **Check browser connection** with the browser open, then closed.
- [ ] Right-click a link → **Download link with Moltrex**, on a site set to Never too. Then turn
      the entry off (Settings → Browser or the options page) and check that it's gone from the
      menu.
- [ ] A link that expires (a file host's "this link is valid for an hour", a cloud drive): pause
      the download halfway, wait until the link is dead, resume. The card should say the link
      expired. Press **Get a new link**, click the download on the page that opens, and the same
      file should go on from where it stopped, with no question.
- [ ] Alt + click a download link: the browser should keep it, and the next normal click should
      go to Moltrex again
- [ ] Quit Moltrex, rename `~/.mozilla/native-messaging-hosts/io.github.darkcodegd.moltrex.json`
      for a moment, and download something. The browser should download it, the icon should get
      its **!**, and the popup should say it can't find Moltrex. Put the file back (or press
      **Check browser connection**).
- [ ] Both themes, and a small window

## When something goes wrong

Write down **what you did**, **what you expected** and **what happened**, and keep the log:

- The log: `~/.local/state/moltrex/log/moltrex.log`. Passwords, cookies and tokens are scrubbed
  before anything is written.
- For more detail, start Moltrex from a terminal with `uv run moltrex --debug`, or turn on
  **Settings → Detailed logs**, then do it again.
- The extension's side: in Firefox, `about:debugging` → This Firefox → Moltrex → **Inspect**. In
  Chrome or Brave, `chrome://extensions` → Moltrex → **service worker**. Check the console there.

Bring the log lines from around that time, plus the steps, to the next session (or open a GitHub
issue). Each bug gets a test that fails first, then the fix.
