# Moltrex design

The look, the motion and the words, as the owner approved them in the Phase 2 design pass
(2026-11-29). The UI is Qt Quick (D40) and the visual design is D41. Screens not drawn here yet
(Settings, first run) are designed in QML as they're built, with these rules.

## The idea

Moltrex is named for molten rock, and it looks like it: dark stone, with heat only where
something is alive. The reference was a dark-fantasy wallpaper. We took its lighting and colour
and left its imagery (no skulls or symbols): it has to look **professional** to everyday users.

Three rules decide most questions:

1. **Heat means activity.** Orange and glow mark what is happening now: a running download, the
   focused control, the primary button. Everything at rest is calm stone.
2. **Colour is never the only signal.** Every state also has a word and an icon (golden rule 7,
   and colour-blind users).
3. **Motion explains a change.** Something appeared, moved, finished or switched. Nothing moves
   for decoration, and everything stops when the system asks for less motion.

## Layout: the main window

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ◆ Moltrex   [+ Add link] [▶ Resume all] [⏸ Pause all]      [Search…]   [☀] [⚙]       │
├──────────────┬──────────────────────────────────────────────────┬───────────────────┤
│ DOWNLOADS    │  DOWNLOAD SPEED  24.6 MB/s    ▁▃▅▆▇▆▅▆▇█▆▅▆▇  [Hide] │ Fedora-KDE….iso   │
│ All        8 │  Peak 31.2 MB/s · total limit: none                  │ ● Downloading     │
│ Downloading 2│ ┌──────────────────────────────────────────────────┐ │                   │
│ Up next    2 │ │ Name           Size  Progress     Speed Left Status│ │ CONNECTIONS 8 of 8│
│ Paused     1 │ │ ISO Fedora…    2.4GB ━━━━━━━──  62% 18 MB/s 50 s ↓ │ │ 1 ━━━━━  2 ━━━━━  │
│ Finished   2 │ │ XZ  blender…   412MB ━━──────  27%  6 MB/s 48 s ↓ │ │ 3 ━━━━   4 ━━━    │
│ Needs attn 1 │ │ ZIP holiday…   1.1GB ━━━━──── 44%          ⏸     │ │ Downloaded …      │
│              │ │ PDF report…    12MB  ━─────── 18%          ⚠     │ │ Saved to …        │
│ CATEGORIES   │ │ …                                                  │ │ Speed limit [0]   │
│ All types  8 │ └──────────────────────────────────────────────────┘ │ [Pause] [Folder…] │
├──────────────┴──────────────────────────────────────────────────┴───────────────────┤
│ 2 downloading · 2 up next · 1 needs attention                412 GB free in ~/Downloads│
└──────────────────────────────────────────────────────────────────────────────────────┘
```

- **Left, full height:** filters by state, then by category (D30's kinds of file: Videos,
  Music… Other), listing only the kinds there are. The two combine ("Finished" + "Videos"). A
  category whose last download leaves drops back to "All types". The sidebar scrolls when the
  window is short.
- **Search** matches names and websites ("kde" finds everything from download.kde.org).
- **History:** the "Finished" view is the history. A strip above the list says so and offers
  "Clear history…": a dialog with "Also move their files to the Trash" ("its file" for one; off by default; the
  button turns to danger when it's on). Removing one finished entry keeps its file; "Move file
  to Trash" in the inspector asks twice, like Cancel. Files only ever go to the Trash, never
  straight to deletion (D43).
- **Middle:** the speed graph (it collapses to a one-line strip with "Hide graph"), then the list.
  The name column gets two thirds of the flexible width, the bar one third: names are what
  people scan for.
- **Right, full height:** the inspector for the selected download: its state, connections (one
  line per connection), details, its own speed limit (D39), and actions. A failed download shows
  its error card here, with the fix button first. A waiting download also shows its place in
  the line ("2 downloads will start before it") and "Start next", ↑ and ↓ (Ctrl+Up/Down): each
  step passes the next *waiting* download, never a finished one a view may hide, and nothing
  running is stopped for it (D21).
- **Bottom:** a status bar with counts and free space.
- Narrow windows (under 1120 px): the inspector slides up below the list only while a download
  is picked, at most half the height, with a close button (Esc in the list closes it too).
  When the column gets short, the graph folds to its strip on its own and comes back when
  there's room; it hides "Show graph" meanwhile. Cramped windows (under 860 px): the sidebar
  folds away behind a Filters button.
- Toasts rise in the bottom right of the list's box, never across the inspector.
- Every text block has a width and wraps: nothing may run past a panel's or card's edge
  (a window test checks the words stay inside their boxes).
- Selection is the user's alone: downloads arriving or the list re-sorting never pick a row.

### Keyboard

| Keys | Does |
|---|---|
| Ctrl+N, Ctrl+L | Add link |
| Ctrl+F | Search (Esc clears it) |
| Up / Down | Pick the previous / next download in the list |
| Ctrl+Up / Ctrl+Down | Move the picked download up or down the waiting line |
| Space | Pause or resume the picked download |
| Enter | Add, in the Add dialog (Ctrl+Enter inside the links box, where Enter starts a line) |

## The Add dialog

```
┌ Add downloads ─────────────────────────────────────┐
│ ┌────────────────────────────────────────────────┐ │
│ │ https://download.kde.org/…/Fedora-KDE-42.iso   │ │
│ │ thanks, here's the other one:                  │ │
│ │ https://cdn.example.org/blender-4.5.tar.xz     │ │
│ └────────────────────────────────────────────────┘ │
│ ✓ 2 links ready · 1 line without a link is skipped │
│ SAVE AS   (one link only)  [The name the website…] │
│ SAVE TO   [~/Downloads, sorted by type         ⌄]  │
│ Each file goes into a folder for its type, like …  │
│ ☐ Add paused, and start later                      │
│                         Cancel  [+ Add 2 downloads] │
└────────────────────────────────────────────────────┘
```

- **Paste anything.** Python finds the links (`ui/links.py`): any `scheme://host` link but
  `file://`, plus `magnet:`, each once, as written. Quotes, brackets and full stops around a
  link come off; a bracket that belongs to it stays. Which links Moltrex can fetch is the
  core's call, and it says so in a toast.
- **The count updates as you type**, so you know before adding what will happen.
- **Save to:** the download folder, sorted by type (the default, D30); a category's folder
  (Videos, Music… Other); or any folder ("Another folder…"). A category or a folder is the
  user's choice, so the file isn't sorted again. The line under the list says where files land.
- **Save as** appears only for a single link, and slides in.
- **Add paused** starts ticked when the "start paused" setting is on.
- The button counts: "Add download", "Add 3 downloads".

Opened any other way (the button, Ctrl+N, the tray), the dialog starts with the links already
on the clipboard, selected (typing or pasting replaces them), and the count line adds "· from
the clipboard" until they're changed. The clipboard is read only at that moment (D44).

### Drag & drop

Links dropped anywhere on the window (from a browser, or any text with links in it) open the
Add dialog with them in, the Add button focused: Enter adds them, and "Save to" is still one
click away. A drop while the dialog is open adds to its links. While a drag is over the window,
the window dims under a molten rim, and a card in the middle says "Drop to download" (the words
sit on the card, so the rows under the scrim never show through them). A dropped file from this computer, or
text without a link, gets a toast saying why nothing happened.

## Settings (D46)

The gear in the top bar (or Ctrl+,) swaps the downloads for the Settings page with a short
cross-fade and slide; "← Downloads" or Esc swaps back.

- **Sections:** Downloads (folder, sort by type, how many at once, add paused) · Speed (the
  total limit) · Behaviour (start on login, what closing the window does, colours), then under
  **Advanced**: File types (each folder's extensions) · Connections (per download, per website,
  the timeout, retries) · Network & proxy (proxy, its address, the user agent) ·
  Troubleshooting (detailed logs, Moltrex's settings and log folders).
- **Rows:** the name, one plain sentence on what it does (including *when* it takes effect),
  the control on the right, and a ↺ that appears only when the value differs from the
  default. A value the core refuses shows its reason in red under the words ("Must be between
  1 and 20."). Units sit inside number fields, so every field lines up.
- **Every control shows what's saved:** a switch flips once the core has saved the change,
  fields and drop-downs follow changes made elsewhere (the theme button, the close dialog),
  and bounds come from the core's own rules. No OK or Apply.
- **Honest words:** "Same as the desktop" for the proxy says it connects directly until
  reading the desktop's proxy lands; "Detailed logs" says it takes effect at the next start.
- **Narrow:** in a narrow column a row's control goes under its words, a long list (File
  types) always takes the full width, and under 760 px the section list becomes a drop-down.
- The sun/moon button and Behaviour → Colours both save `app.theme`.

## The app icon (D47, D48)

A volcano whose lava pours out of the crater as a download arrow, in the Obsidian & Ember
colours, with no tile behind it. Two drawings: `moltrex-small.svg` (bolder rim, bigger arrow,
no glow or sparks) for 16-32 px, the tray and the header; `moltrex.svg` for 48 px and up. The
one-colour `moltrex-symbolic.svg` is for icon themes. Change an SVG, then run
`uv run python scripts/render_icons.py` to rebuild `data/icons/hicolor`.

## The tray and closing the window (D44)

- The tray icon: a left click shows or hides the window; its menu has Show Moltrex, Add link…,
  Resume all, Pause all and Quit Moltrex; its tooltip is the status bar's summary plus the total
  speed while something downloads.
- The first time the window closes, a dialog asks: **"Keep downloading in the background?"**
  It says how many downloads are still going, where the icon is ("next to the clock") and that
  the answer can be changed in Settings. *Keep running in the tray* has the focus. The dialog
  fades out first, then the window hides (a hidden window stops animating).
- Where there's no tray, closing quits and a login start opens the window: Moltrex is never
  running with nothing to click.
- Trays take no drops (the StatusNotifierItem spec has no such call). Drag a link over
  Moltrex's taskbar entry instead: KDE raises the window, and the drop lands there.

## The browser (D57, D58)

Mockups: https://claude.ai/artifact/4bu3zyP4kRcJKimZXbyLwm (options C and D, chosen).

- **"Download with Moltrex?"** is a small window of Moltrex's own, not the extension's popup
  or a card on the page. While it asks, the browser's copy waits paused.
  ```
  ┌ Moltrex ───────────────────────────────────────────── × ┐
  │ Download with Moltrex?                                  │
  │ Firefox started a download from lumen-linux.example.    │
  │ ┌───┐ Lumen-KDE-Live-x86_64-44.iso                      │
  │ │ISO│ 2.40 GB · Disc image                              │
  │ └───┘                                                   │
  │ SAVE TO [Downloads, sorted by type            ⌄]        │
  │ Goes to ~/Downloads/Disc images. 41.2 GB free after.    │
  │ ☐ Do the same for lumen-linux.example from now on       │
  │ [Let the browser download it] [⤓ Download with Moltrex] │
  └─────────────────────────────────────────────────────────┘
  ```
  Enter downloads with Moltrex, Esc lets the browser have it. Ticked, the box turns the
  answer into an Always or Never rule for the site.
- **Without asking** (the mode, or a site set to Always): a notification, "Downloading with
  Moltrex", with *Show in Moltrex* and *Let the browser have it*.
- **The toolbar popup:** connected / not running ("Start Moltrex" starts it in the tray) / not
  installed; a "Catch downloads" switch; this site's Ask · Always · Never; what's downloading
  now (three rows, then "and N more in Moltrex", so the buttons stay inside a browser's
  ~600 px popup); *Open Moltrex* and *Rules…*. With catching off, the switch's line still
  names sites set to Always, because a site's rule comes first (D65), and the site row stays
  live rather than dimmed (D67).
- **Saying why the browser kept a download** (D71): an orange "!" on the toolbar icon, the
  reason as its tooltip, and the same words in a band under the popup's header (an amber
  triangle, at most three lines, the full text on hover). The band costs the list one row,
  so the buttons still fit. Opening the popup clears it. Each reason is said once per browser
  session: no desktop notification, which would need a permission Chrome warns about.
- **The rules** live in Moltrex: Settings → Browser and the extension's options page show and
  edit the same ones. Sections: when a download starts (ask / download with Moltrex / leave
  it to the browser), what goes to Moltrex (skip files under 1 MB; types left to the browser),
  sites (Always / Never), shortcuts and menus (hold Alt to let the browser have one; the
  right-click item), private windows (off: Moltrex never sees them). With Moltrex not
  running, the page says so, offers "Start Moltrex", and its controls rest.
- The extension's pages are drawn in Moltrex's look and follow the browser's light or dark
  setting.

## Colour

Two themes. The app follows the system's light/dark setting, and Settings can override it.
Text pairs meet WCAG AA (4.5:1) in both.

| Token | Obsidian & Ember (dark, default) | Ash (light) | Used for |
|---|---|---|---|
| `bg` | `#120C0A` | `#F3F3F5` | window background |
| `surface` | `#1A120F` | `#FFFFFF` | panels, the list |
| `surface2` | `#241915` | `#ECECEF` | buttons, hovers, chips |
| `raised` | `#2E211B` | `#FFFFFF` | hovered buttons, toasts |
| `border` | `#3A2A22` | `#D9D9DE` | dividers, outlines |
| `text` | `#EDE0CF` | `#1B1B1F` | main text |
| `text2` | `#A99A8F` | `#5C5C66` | secondary text, labels |
| `accent` | `#F26B1D` | `#C2410C` | primary buttons, selection, focus |
| `accentText` | `#FF8A3D` | `#B23A0A` | orange text (selected filter, active state) |
| `onAccent` | `#1A0D06` | `#FFFFFF` | text on a primary button |
| `molten` | `#FFB347` | `#FF9A3C` | the bright part of the flow, the hot edge |
| `emberDeep` | `#B8400E` | `#A8360A` | the dark part of the flow |
| `cooled` | `#6E3529` | `#A9A9B3` | paused bars |
| `gold` / `goldFill` | `#D9B26A` / `#A8843F` | `#8F6A00` / `#D9A82E` | finished: text / bar |
| `crimson` | `#F0545C` | `#C42032` | errors only |
| `wine` / `wineBorder` | `#2C0D12` / `#5E1A25` | `#FDEEEE` / `#F3C4C6` | error card |
| `track` | `#2B1F1A` | `#E3E3E8` | empty progress track |
| `sel` | `#2A1B15` | `#FDEDE3` | selected row and filter |

Rules: orange is never an error and crimson is never decoration. The light theme stays
**neutral**: only ember is warm (a warm-grey version looked brown and was rejected).

### Download states

| State | Bar | Word and icon |
|---|---|---|
| Downloading | molten gradient flowing slowly left, a small glowing head | "Downloading", ↓, `accentText` |
| Paused | `cooled`, still | "Paused", ⏸, `text2` |
| Up next | empty track | "Up next" / "2nd in line", clock, `text2` |
| Finished | `goldFill`, plus one soft gold pulse when it finishes | "Finished", ✓, `gold` |
| Needs attention | `crimson`, stopped where it failed | the error's short title, ⚠, `crimson` |

## Type

- **Space Grotesk** (600) for the name, headings and big numbers.
- **Inter** (400/500/600) for everything else, with tabular figures so numbers don't jiggle.
- Body 13.5 px, secondary 12–12.5 px, section labels 11–12 px uppercase with letter spacing.
- Both fonts are OFL. Until they're bundled, the system sans is the fallback.

## Motion

| Token | Duration | For |
|---|---|---|
| `fast` | 120 ms | hover, press (buttons shrink to 97 %) |
| `med` | 220 ms | selection, inspector content, theme crossfade, list rows appearing |
| `slow` | 320 ms | panels collapsing, toasts |

- One easing for everything: ease-out (`Easing.OutCubic`).
- Progress glides between the core's updates (about 5 per second, golden rule 2); the bar
  never jumps.
- The molten flow takes 3 s per cycle. The glow is subtle: only the bar's head and focus rings.
- Finishing a download: the bar turns gold with one soft pulse, and a toast slides up from the
  bottom right with Open / Show in folder.
- **Less motion:** KDE's animation speed setting (and GNOME's "reduce animations") scales or
  turns off every animation, including the flow. That's read in `platform/` (golden rule 8).

### Performance rules (this is a long-running background app)

- List rows are delegates: only visible rows exist, so 500 downloads cost the same as 20.
- No per-row timers. One shared animation clock drives everything that moves.
- Nothing animates while the window is hidden or minimised.
- No effect layers (shadows, blur, opacity effects) on list rows. The glow is drawn, not an effect.
- The speed graph keeps a fixed-size ring buffer of samples and redraws about once a second.
- Rows kept ready just outside the view draw nothing until they scroll in. (This also sidesteps
  a Qt 6.12 bug in the software renderer, used without a GPU and in VMs: a `Shape` lying wholly
  outside its clip is drawn anyway. The OpenGL renderer clips correctly.)

## Components

The app has its own small component set (no Kirigami), each one a QML file in
`ui/qml/Moltrex/`: `Button` (primary / normal / ghost / danger, small, square icon),
`MoltenBar`, `StatusLabel`, `TypeBadge`, `NavItem`, `SpeedGraph`, `JobRow` (with the shared
`ListColumns`), `Inspector`, `ErrorCard`, `ToastStack`, `Modal` (the frame every dialog
shares), `AddDialog`, `ClearHistoryDialog`, `CloseDialog`, `Tray`, `EmptyState`,
`TextField`, `Select` (a drop-down), `CheckBox`, `Switch`, `SettingRow`, `SettingsPage`, `ToolTip`, `FocusRing`, `Icon` (with the `Icons` path set), `Logo`, `SectionLabel`,
and the `Clock` singleton every moving thing shares.

- Buttons are at least 40 px tall (32 px for small ones inside panels).
- Corners: 8 px for controls, 10–12 px for cards and panels.
- Focus: a 2 px `accentText` ring, offset 2 px, on every control.
- Popups (`QtQuick.Templates`) set their own implicit size: Templates leave that to the style,
  and we are the style. Without it a popup is 0 px tall.

## Icons

Line icons on a 24 px grid, 1.8 px stroke, round caps, drawn at 16 px (14 px in status labels):
add, resume, pause, cancel, search, settings, sun and moon, check, warning, folder, download,
retry, clock, link. A Lucide-style set (ISC licence) fits. They take the text colour, never a
colour of their own. The app icon is the molten droplet (a placeholder until the app-icon item).

## Words (golden rule 6)

- **Buttons are verbs** that say what happens: "Add link", "Sign in…", "Try again", "Show in
  folder", "Start over". An ellipsis means a dialog follows.
- **Errors are two parts:** what happened, in one plain sentence, then the button that fixes
  it. "intranet.example.com wants a username and password before it sends the rest." → Sign
  in…. Codes go under "Details".
- **Say what the user cares about:** "about 50 s left", "picks up where it left off", "0 means
  no limit of its own". No jargon on the plain pages; Advanced may use exact terms.
- **Sentence case** everywhere, never Title Case. Numbers use units people know: MB/s, GB.
- Every string goes through `tr()`.
