// SPDX-License-Identifier: GPL-3.0-or-later
// The content script on every page (D58, D70). It does one thing: when the user clicks with the
// bypass key held, it tells the background, so the download that click starts stays in the
// browser. It sends no page data: the message is always the same few bytes. It runs in the
// extension's isolated world, so the page can't see it or its copy of the key.
//
// Firefox does nothing at all for Alt+click on a link, so no download would follow, and the
// bypass would be left for the next click (D77). There, that click becomes one without Alt.
// Chromium downloads the link by itself.
//
// Only real clicks count (`isTrusted`): a page can make up a click with Alt held, not a person's.

import { BYPASS_MESSAGE, type BypassKey, held, onLink } from "./bypass";

const firefox = navigator.userAgent.includes("Firefox");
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
    const dead = firefox && key === "alt" && onLink(event.composedPath());
    // Alt+drag selects a link's words in Firefox, and ends in a click too: leave that alone.
    if (dead && getSelection()?.isCollapsed === false) return;
    chrome.runtime.sendMessage(BYPASS_MESSAGE).catch(() => undefined); // reloaded meanwhile: no one to tell
    if (dead) clickWithoutAlt(event);
  },
  { capture: true },
);

/** The same click, as if Alt weren't held: the page and Firefox see only this one. */
function clickWithoutAlt(event: MouseEvent): void {
  const target = event.composedPath()[0];
  if (target === undefined) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  target.dispatchEvent(
    new MouseEvent("click", {
      bubbles: true, cancelable: true, composed: true, detail: event.detail, button: event.button,
      clientX: event.clientX, clientY: event.clientY, screenX: event.screenX, screenY: event.screenY,
    }),
  );
}
