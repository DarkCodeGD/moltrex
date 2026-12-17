// SPDX-License-Identifier: GPL-3.0-or-later
// A new link for a download whose link expired (D73): the extension's half of `open_page`.
//
//   Moltrex ── open_page {url, job} ──► a new tab with the page the download came from
//                                       and `job` is awaited for 30 minutes
//   the user clicks the link again ───► the catcher asks Moltrex about it, whatever the cached
//                                       rules say: only Moltrex can tell whether it's that file
//   caught {decision: moltrex, job} ──► that one has its link: no longer awaited
//
// Without the awaiting, "skip small files" or a Never site would keep the very link Moltrex is
// waiting for in the browser, and the refresh would fail without a word. Any other download
// caught meanwhile is judged by the app with the same rules, so it ends up where it always would.
//
// The browser APIs come in through `NewLinkDeps`, so the tests drive it with fakes.

import { BridgeError, type Answer } from "./bridge";
import type { Envelope } from "./protocol";

export const AWAIT_MS = 30 * 60 * 1000; // time to sign in and find the link again
const MAX_AWAITED = 50;

export interface BrowserWindow {
  id?: number | undefined;
  type?: string | undefined;
  incognito?: boolean | undefined;
}

export interface NewLinkDeps {
  /** The window used last, and all of them. */
  windows: { last(): Promise<BrowserWindow | undefined>; all(): Promise<BrowserWindow[]> };
  /** A new tab in front, in that window (undefined: in a new one), with the window raised. */
  openTab(url: string, windowId: number | undefined): Promise<void>;
  /** Job id → until when it's awaited. Session storage: it outlives the background script. */
  store: { get(): Promise<Record<string, number>>; set(awaited: Record<string, number>): Promise<void> };
  now?: () => number;
}

export class NewLinks {
  private readonly now: () => number;

  constructor(private readonly deps: NewLinkDeps) {
    this.now = deps.now ?? Date.now;
  }

  /** An app's request. `page_opened` says whether the tab is there. */
  async handle(request: Envelope): Promise<Answer> {
    if (request.type !== "open_page") {
      return new BridgeError("unsupported", `The extension doesn't take ${request.type}.`);
    }
    const { url, job } = request;
    if (typeof url !== "string" || !isWebPage(url)) return { type: "page_opened", fields: { ok: false } };
    if (typeof job === "string" && job !== "") await this.await(job); // first: the click may be quick
    await this.deps.openTab(url, await this.normalWindow());
    return { type: "page_opened", fields: { ok: true } };
  }

  /** Whether Moltrex is waiting for a link, so it must hear of every download. */
  async any(): Promise<boolean> {
    return Object.keys(await this.live()).length > 0;
  }

  /** Moltrex took this link for `job`: it's no longer awaited. */
  async got(job: unknown): Promise<void> {
    if (typeof job !== "string") return;
    const awaited = await this.live();
    if (!Object.hasOwn(awaited, job)) return;
    delete awaited[job];
    await this.deps.store.set(awaited);
  }

  private async await(job: string): Promise<void> {
    const entries = Object.entries(await this.live()).filter(([id]) => id !== job);
    entries.push([job, this.now() + AWAIT_MS]);
    await this.deps.store.set(Object.fromEntries(entries.slice(-MAX_AWAITED)));
  }

  private async live(): Promise<Record<string, number>> {
    const now = this.now();
    return Object.fromEntries(Object.entries(await this.deps.store.get()).filter(([, until]) => until > now));
  }

  /** The last used normal window, never a private one: the page goes into that one's history. */
  private async normalWindow(): Promise<number | undefined> {
    const usable = (w: BrowserWindow | undefined): w is BrowserWindow =>
      w?.id !== undefined && w.incognito !== true && (w.type ?? "normal") === "normal";
    const last = await this.deps.windows.last().catch(() => undefined);
    return usable(last) ? last.id : (await this.deps.windows.all()).find(usable)?.id;
  }
}

function isWebPage(url: string): boolean {
  try {
    return ["http:", "https:"].includes(new URL(url).protocol);
  } catch {
    return false;
  }
}

/** The page a download was clicked on. The referrer says so, unless the site cuts it down to its
 * front page (most do, for a file on another host). Then the tab in front is the page, if it's
 * of that same site: anything else is a guess, and a wrong page is worse than the front page. */
export function pageBehind(
  referrer: string | undefined,
  tab: { url?: string | undefined; incognito?: boolean | undefined } | undefined,
  incognito: boolean,
): string | null {
  if (!referrer || !tab?.url || (tab.incognito === true) !== incognito) return null;
  try {
    const [from, shown] = [new URL(referrer), new URL(tab.url)];
    const cut = from.pathname === "/" && from.search === "";
    return cut && isWebPage(tab.url) && from.origin === shown.origin ? tab.url : null;
  } catch {
    return null;
  }
}
