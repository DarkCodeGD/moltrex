// SPDX-License-Identifier: GPL-3.0-or-later
// "Download link with Moltrex" in the right-click menu (D69): the extension's half of `add`.
//
//   right-click a link ──► an http(s) link? a private window Moltrex may see?
//                               │ no                      │ yes
//                               ▼                         ▼
//                  the browser downloads it     `add` (start: true), with the link's own
//                                               cookies, the page as its referrer
//                                                         │ added ──► done
//                                                         │ refused, unreachable, an older
//                                                         ▼ Moltrex without `add`
//                                               the browser downloads it
//
// A click always ends in a download: the user asked for this file, so when Moltrex can't take
// it, the browser does, and `onFallback` hears why (notice.ts says so, once). Unlike catching, no rule applies: the user chose Moltrex for this
// link. The one exception is a private window while `private_windows` is off. The settings
// promise that Moltrex never sees those, so nothing of the link leaves the browser.
//
// The browser APIs come in through `LinkMenuDeps`, so the tests drive it with fakes.

import { BridgeError } from "./bridge";
import { type CatcherDeps, type Download, type Item, cookiesFor } from "./catcher";
import type { Why } from "./notice";
import type { Envelope, Welcome } from "./protocol";
import type { Rules } from "./rules";

export const MENU_ID = "moltrex-download-link";
export const MENU_TITLE = "Download link with Moltrex";
/** Only links Moltrex can fetch again get the entry (not `blob:`, `data:`, `file:` …). */
export const LINK_PATTERNS = ["http://*/*", "https://*/*"];

/** What the menu's click tells about where the link was. */
export interface Clicked {
  menuItemId: string | number;
  linkUrl?: string | undefined;
  pageUrl?: string | undefined;
  frameUrl?: string | undefined;
}

/** The tab it was clicked in, as far as the menu needs it. */
export interface Tab {
  id?: number | undefined;
  index?: number | undefined;
  windowId?: number | undefined;
  url?: string | undefined;
  incognito?: boolean | undefined;
  cookieStoreId?: string | undefined; // Firefox's container or private store
}

/** Why the browser downloaded the link instead. */
export type FallbackReason = "unsupported" | "private" | "unreachable" | "refused" | "old_app";

export interface LinkMenuDeps {
  bridge: {
    open(options: { start?: boolean }): Promise<Welcome>;
    request(type: string, fields?: Record<string, unknown>, options?: { start?: boolean }): Promise<Envelope>;
  };
  rules: { get(): Promise<Rules> };
  cookies: CatcherDeps["cookies"];
  headers(): Record<string, string>;
  /** The browser's own download of `url`, in the tab's window (private stays private). */
  browserDownload(url: string, tab: Tab): Promise<void>;
  /** The browser took it instead, and why (notice.ts); not for links Moltrex can't fetch. */
  onFallback?: (why: Why) => void;
  log?: (message: string) => void;
}

export type Outcome = { taken: true; job: string } | { taken: false; reason: FallbackReason };

export class LinkMenu {
  constructor(private readonly deps: LinkMenuDeps) {}

  /** The entry was clicked. Resolves once the link is with Moltrex or the browser. */
  async onClicked(info: Clicked, tab: Tab | undefined): Promise<Outcome | null> {
    if (info.menuItemId !== MENU_ID || !info.linkUrl) return null;
    const url = info.linkUrl;
    const where: Tab = tab ?? {};
    if (!/^https?:\/\//i.test(url)) return this.fallback(url, where, "unsupported", null);
    const rules = await this.deps.rules.get();
    if (where.incognito === true && !rules.private_windows) {
      return this.fallback(url, where, "private", { kind: "private" });
    }
    try {
      const welcome = await this.deps.bridge.open({ start: true }); // the user just asked for it
      if (!welcome.features.includes("add")) return this.fallback(url, where, "old_app", { kind: "old_app" });
      const download = await this.describe(url, info, where);
      const reply = await this.deps.bridge.request("add", { downloads: [download] }, { start: true });
      const [job] = Array.isArray(reply.added) ? reply.added.filter((id) => typeof id === "string") : [];
      if (job !== undefined) return { taken: true, job };
      return this.fallback(url, where, "refused", { kind: "refused", message: refusal(reply) });
    } catch (error) {
      const why = error instanceof BridgeError ? `${error.code}: ${error.message}` : String(error);
      this.deps.log?.(`Moltrex couldn't take a link (${why}); the browser downloads it.`);
      const reported: Why = error instanceof BridgeError
        ? { kind: "bridge", code: error.code, message: error.message }
        : { kind: "failed" };
      return this.fallback(url, where, "unreachable", reported);
    }
  }

  private async describe(url: string, info: Clicked, tab: Tab): Promise<Download> {
    const item: Item = { id: -1, url, incognito: tab.incognito === true };
    if (tab.cookieStoreId) item.cookieStoreId = tab.cookieStoreId;
    return {
      url,
      final_url: null,
      referrer: info.frameUrl || info.pageUrl || null, // the page that showed the link
      page_url: info.pageUrl || tab.url || null,
      filename: null,
      mime: null,
      size: null,
      private: tab.incognito === true,
      cookies: await cookiesFor(this.deps.cookies, [url], item),
      headers: this.deps.headers(),
    };
  }

  private async fallback(url: string, tab: Tab, reason: FallbackReason, why: Why | null): Promise<Outcome> {
    if (why !== null) this.deps.onFallback?.(why);
    try {
      await this.deps.browserDownload(url, tab);
    } catch (error) {
      this.deps.log?.(`The browser couldn't download the link either (${String(error)}).`);
    }
    return { taken: false, reason };
  }
}

/** Moltrex's own reason for turning the link down, from `added.failed`. */
function refusal(reply: Envelope): string | null {
  const failed = Array.isArray(reply.failed) ? reply.failed : [];
  const first = failed[0] as { message?: unknown } | undefined;
  return typeof first?.message === "string" && first.message !== "" ? first.message : null;
}
