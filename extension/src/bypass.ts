// SPDX-License-Identifier: GPL-3.0-or-later
// The bypass key (D58, D70): hold it while clicking, and the browser keeps that one download.
//
//   a page (content.ts) ── a real click with the key held ──► the background: arm()
//   downloads.onCreated ── the catcher asks take() first ──► armed: leave it to the browser
//
// The browser doesn't say which click started a download, so the bypass is "the next download
// to start within BYPASS_MS of the click", used up by that one. A download may start a few
// seconds after its click (a redirect, a slow server), hence the window. One that starts by
// itself in those seconds would stay in the browser instead: harmless, the user can still send
// it to Moltrex.
//
// The content script imports only `held` and `onLink` from here, so its bundle stays a few hundred bytes.

import type { Rules } from "./rules";

export type BypassKey = Rules["bypass_key"];

/** How long after the click its download may start. */
export const BYPASS_MS = 15_000;

/** What content.ts sends the background: nothing else, and nothing from the page. */
export const BYPASS_MESSAGE = Object.freeze({ moltrex: "bypass" });

export interface Modifiers {
  altKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
}

/** Exactly that combination: with "alt", Ctrl+Alt is a different key, as it is for the user. */
export function held(key: BypassKey, e: Modifiers): boolean {
  switch (key) {
    case "alt":
      return e.altKey && !e.ctrlKey && !e.shiftKey && !e.metaKey;
    case "shift":
      return e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey;
    case "ctrl+alt":
      return e.ctrlKey && e.altKey && !e.shiftKey && !e.metaKey;
    default:
      return false;
  }
}

/** Whether a click landed on a link (`path` is its `composedPath()`, innermost first). */
export function onLink(path: readonly unknown[]): boolean {
  return path.some((node) => {
    const { localName, href } = node as { localName?: unknown; href?: unknown };
    return (localName === "a" || localName === "area") && typeof href === "string" && href !== "";
  });
}

export function isBypassMessage(message: unknown): boolean {
  return typeof message === "object" && message !== null && (message as { moltrex?: unknown }).moltrex === "bypass";
}

/** Sent by this extension's content script, from inside a tab: never a page of its own, which
 * has no reason to, and never anyone else (the page itself can't reach `runtime.sendMessage`). */
export function fromContentScript(sender: { id?: string | undefined; tab?: unknown }, ownId: string): boolean {
  return sender.id === ownId && sender.tab !== undefined && sender.tab !== null;
}

/** The one-shot, kept in memory and in session storage: a Chromium service worker may be
 * started afresh by the download itself. */
export class Bypass {
  private until = 0;

  constructor(
    private readonly store: { get(): Promise<number>; set(until: number): Promise<void> },
    private readonly now: () => number = Date.now,
  ) {}

  async arm(): Promise<void> {
    this.until = this.now() + BYPASS_MS;
    await this.store.set(this.until);
  }

  /** True once for the first download inside the window, which uses it up. */
  async take(): Promise<boolean> {
    const until = Math.max(this.until, await this.store.get());
    if (until === 0 || this.now() > until) return false;
    this.until = 0;
    await this.store.set(0);
    return true;
  }
}
