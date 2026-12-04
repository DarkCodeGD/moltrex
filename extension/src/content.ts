// SPDX-License-Identifier: GPL-3.0-or-later
// The content script on every page (D58, D70). It does one thing: when the user clicks with the
// bypass key held, it tells the background, so the download that click starts stays in the
// browser. It reads nothing from the page, changes nothing in it, and sends no page data: the
// message is always the same few bytes. It runs in the extension's isolated world, so the page
// can't see it or its copy of the key.
//
// Only real clicks count (`isTrusted`): a page can make up a click with Alt held, not a person's.

import { BYPASS_MESSAGE, type BypassKey, held } from "./bypass";

let key: BypassKey = "alt"; // the app's default, until the cached rules say otherwise

function keyOf(rules: unknown): BypassKey | null {
  const value = (rules as { bypass_key?: unknown } | undefined)?.bypass_key;
  return value === "alt" || value === "shift" || value === "ctrl+alt" || value === "none" ? value : null;
}

void chrome.storage.local.get("rules").then(({ rules }) => {
  key = keyOf(rules) ?? key;
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.rules) key = keyOf(changes.rules.newValue) ?? key;
});

addEventListener(
  "click",
  (event) => {
    if (!event.isTrusted || !held(key, event)) return;
    chrome.runtime.sendMessage(BYPASS_MESSAGE).catch(() => undefined); // reloaded meanwhile: no one to tell
  },
  { capture: true, passive: true },
);
