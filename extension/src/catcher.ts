// SPDX-License-Identifier: GPL-3.0-or-later
// Catching the browser's downloads (D57, D65): the extension's half of `catch`.
//
//   downloads.onCreated ──► the bypass key held? ── yes ──► untouched (bypass.ts)
//                                    │ no
//                           judge with the cached rules ── leave ──► untouched
//                                    │ ask / take
//                                    ▼
//            pause the browser's copy, send `catch` (cookies for its address only)
//                                    │ … the user decides in Moltrex's own window …
//                                    ▼
//            caught "moltrex" ──► cancel + erase the browser's copy
//            caught "browser", an error, Moltrex gone ──► resume it
//
// If the user cancels the paused download in the browser meanwhile, `withdraw` tells Moltrex
// to close its question. Every download it pauses is noted in session storage until it's
// settled, so a background script that dies mid-question never leaves one paused for good: the
// next start resumes them (`recover`).
//
// The browser APIs come in through `CatcherDeps`, so the tests drive it with fakes.

import { BridgeError } from "./bridge";
import type { Why } from "./notice";
import type { Envelope } from "./protocol";
import { type Rules, asRules, judge } from "./rules";

/** What the catcher reads from a download item (both browsers' common ground, plus Firefox's
 * cookie store and Chromium's final address where each has them). */
export interface Item {
  id: number;
  url: string;
  finalUrl?: string;
  referrer?: string;
  filename?: string;
  mime?: string;
  totalBytes?: number;
  fileSize?: number;
  incognito?: boolean;
  cookieStoreId?: string;
  byExtensionId?: string;
  state?: string;
}

export interface ItemChange {
  id: number;
  state?: { current?: string };
  error?: { current?: string };
}

export interface BrowserCookie {
  name: string;
  value: string;
  domain: string;
  path: string;
  secure: boolean;
  httpOnly: boolean;
  hostOnly: boolean;
  session: boolean;
  expirationDate?: number;
}

export interface CatcherDeps {
  bridge: {
    request(
      type: string,
      fields?: Record<string, unknown>,
      options?: { start?: boolean; onSent?: (id: number) => void },
    ): Promise<Envelope>;
    notify(type: string, fields?: Record<string, unknown>): boolean;
  };
  downloads: {
    pause(id: number): Promise<void>;
    resume(id: number): Promise<void>;
    cancel(id: number): Promise<void>;
    erase(query: { id: number }): Promise<unknown>;
    /** The item as the browser has it now (Firefox learns a download's size after listing it). */
    find(id: number): Promise<Item | undefined>;
  };
  /** The cookies the browser would send to `url`, from that download's cookie store. */
  cookies(url: string, item: Item): Promise<BrowserCookie[]>;
  rules: { get(): Promise<Rules>; set(rules: Rules): Promise<void> };
  /** Download ids paused and not yet settled, kept where a restart of the script finds them. */
  paused: { add(id: number): Promise<void>; remove(id: number): Promise<void>; all(): Promise<number[]> };
  headers(): Record<string, string>;
  /** This extension's id: downloads it started itself are never caught. */
  ownId: string;
  /** Bring the cached rules up to date before judging, if that's quick (D72): a session
   * Moltrex can answer at once. Never starts Moltrex. */
  refresh?: () => Promise<void>;
  /** The page a download was clicked on, when its referrer doesn't say (newlink.ts). */
  page?: (item: Item) => Promise<string | null>;
  /** Downloads waiting in Moltrex for a new link (newlink.ts, D73): while there are any, the
   * app hears of every download, since only it can tell whether one is the file it waits for. */
  newLinks?: { any(): Promise<boolean>; got(job: unknown): Promise<void> };
  /** The bypass key's one-shot (bypass.ts): true once, for a download the user's click with
   * the key held started. */
  bypass?: { take(): Promise<boolean> };
  /** The browser kept a download because Moltrex couldn't take it, and why (notice.ts). Not
   * for the user's own "no", a rule, or a link Moltrex can't fetch: those aren't failures. */
  onFallback?: (why: Why) => void;
  log?: (message: string) => void;
}

export const MAX_COOKIES = 1000;
const SIZE_ATTEMPTS = 5; // ~0.4 s at most, for a size the browser hasn't read yet
const SIZE_WAIT_MS = 100;

/** A download's size in bytes, if the browser knows it. */
function sizeOf(item: Item | undefined): number | null {
  const size = [item?.totalBytes, item?.fileSize].find((n) => typeof n === "number" && n > 0);
  return size ?? null;
}
/** A `caught` "browser" for these reasons is the rules or the user at work, not a failure
 * (PROTOCOL.md: any other reason counts as `failed`). */
const EXPECTED: ReadonlySet<string> = new Set(["user", "rule", "unsupported", "withdrawn"]);
const MAX_COOKIE_PART = 8 * 1024;

interface Pending {
  catchId: number | null;
  cancelled: boolean;
}

export class Catcher {
  private readonly pending = new Map<number, Pending>();

  constructor(private readonly deps: CatcherDeps) {}

  /** A download started in the browser. Resolves once it's settled one way or the other. */
  async onCreated(item: Item): Promise<void> {
    if (!catchable(item, this.deps.ownId)) return;
    if (await this.deps.bypass?.take()) {
      this.deps.log?.("The bypass key was held: the browser keeps this download.");
      return;
    }
    await this.deps.refresh?.();
    const download = this.describe(item);
    const rules = await this.deps.rules.get();
    const awaited = (await this.deps.newLinks?.any()) === true && (!download.private || rules.private_windows);
    if (!awaited && judge(rules, download).action === "leave") return;
    // Firefox lists a download before it knows the size, and learns it from the first bytes: so
    // watch it for a moment before pausing, or "skip small files" could never apply there.
    // (An awaited file is recognised by its size, so then it's worth the wait too.)
    if (download.size === null && (awaited || rules.min_size > 0) && (await this.learnSize(item.id, download))) {
      if (!awaited && judge(await this.deps.rules.get(), download).action === "leave") return;
    }

    const pending: Pending = { catchId: null, cancelled: false };
    try {
      await this.deps.downloads.pause(item.id);
    } catch {
      return; // finished already, or not pausable: the browser keeps it, as if never caught
    }
    this.pending.set(item.id, pending);
    await this.deps.paused.add(item.id);
    try {
      download.page_url = (await this.deps.page?.(item).catch(() => null)) ?? null;
      download.cookies = await cookiesFor(this.deps.cookies, [item.url, item.finalUrl], item);
      if (pending.cancelled) {
        await this.settle(item.id, pending, false); // cancelled before Moltrex heard of it
        return;
      }
      const reply = await this.deps.bridge.request("catch", { download }, {
        start: true, // the user just started a download that needs Moltrex (PROTOCOL.md)
        onSent: (id) => {
          pending.catchId = id;
          if (pending.cancelled) this.deps.bridge.notify("withdraw", { catch: id });
        },
      });
      const taken = reply.type === "caught" && reply.decision === "moltrex";
      await this.settle(item.id, pending, taken);
      if (taken) await this.deps.newLinks?.got(reply.job);
      if (!taken && !EXPECTED.has(String(reply.reason))) this.deps.onFallback?.({ kind: "failed" });
      await this.refreshRules(reply);
    } catch (error) {
      const why = error instanceof BridgeError ? error.code : String(error);
      this.deps.log?.(`Moltrex didn't take a download (${why}); the browser keeps it.`);
      await this.settle(item.id, pending, false);
      this.deps.onFallback?.(
        error instanceof BridgeError
          ? { kind: "bridge", code: error.code, message: error.message }
          : { kind: "failed" },
      );
    }
  }

  /** The browser's download list changed: a paused catch the user cancelled is withdrawn. */
  onChanged(change: ItemChange): void {
    const pending = this.pending.get(change.id);
    if (pending === undefined || change.state?.current !== "interrupted") return;
    pending.cancelled = true;
    if (pending.catchId !== null) this.deps.bridge.notify("withdraw", { catch: pending.catchId });
  }

  /** At the script's start: resume whatever an earlier run paused and never settled. */
  async recover(): Promise<void> {
    for (const id of await this.deps.paused.all()) {
      if (this.pending.has(id)) continue;
      try {
        await this.deps.downloads.resume(id);
      } catch {
        // gone, or the user resumed or cancelled it meanwhile
      }
      await this.deps.paused.remove(id);
    }
  }

  private async settle(id: number, pending: Pending, moltrex: boolean): Promise<void> {
    this.pending.delete(id); // first: our own cancel below must not look like the user's
    try {
      if (pending.cancelled) {
        // The user cancelled it in the browser: nothing left to resume or remove.
      } else if (moltrex) {
        await this.deps.downloads.cancel(id);
        await this.deps.downloads.erase({ id });
      } else {
        await this.deps.downloads.resume(id);
      }
    } catch {
      // The download changed under us (the user resumed or removed it): nothing to undo.
    } finally {
      await this.deps.paused.remove(id);
    }
  }

  /** Read the size again as the browser learns it, waiting a moment for it at most. */
  private async learnSize(id: number, download: Download): Promise<boolean> {
    for (let attempt = 0; attempt < SIZE_ATTEMPTS; attempt++) {
      const size = sizeOf(await this.deps.downloads.find(id).catch(() => undefined));
      if (size !== null) {
        download.size = size;
        return true;
      }
      await new Promise((r) => setTimeout(r, SIZE_WAIT_MS));
    }
    return false; // the server never said: it stays unknown, and the rules ask
  }

  /** The rules the app has now, if they moved on from the cached copy. */
  private async refreshRules(reply: Envelope): Promise<void> {
    const cached = await this.deps.rules.get();
    if (typeof reply.rules_rev !== "number" || reply.rules_rev === cached.rev) return;
    try {
      const answer = await this.deps.bridge.request("get_rules");
      const rules = asRules(answer.rules);
      if (rules !== null) await this.deps.rules.set(rules);
    } catch {
      // the next welcome brings them anyway
    }
  }

  private describe(item: Item): Download {
    const size = sizeOf(item);
    return {
      url: item.url,
      final_url: item.finalUrl && item.finalUrl !== item.url ? item.finalUrl : null,
      referrer: item.referrer || null,
      page_url: null,
      filename: baseName(item.filename) || null,
      mime: item.mime || null,
      size,
      private: item.incognito === true,
      cookies: [],
      headers: this.deps.headers(),
    };
  }
}

/** Only the cookies the browser would send to `urls` (a download's address and where it ended
 * up), each once, from `item`'s cookie store (golden rule 4). The right-click menu uses it too. */
export async function cookiesFor(
  cookies: CatcherDeps["cookies"],
  urls: readonly (string | null | undefined)[],
  item: Item,
): Promise<WireCookie[]> {
  const seen = new Map<string, WireCookie>();
  for (const url of new Set(urls.filter((u): u is string => !!u))) {
    for (const c of await cookies(url, item)) {
      if (c.name.length > MAX_COOKIE_PART || c.value.length > MAX_COOKIE_PART || !c.name) continue;
      seen.set(`${c.name}\u0000${c.domain}\u0000${c.path}`, {
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path || "/",
        secure: c.secure,
        http_only: c.httpOnly,
        host_only: c.hostOnly,
        expires: c.session || c.expirationDate === undefined ? null : Math.floor(c.expirationDate),
      });
    }
  }
  return [...seen.values()].slice(0, MAX_COOKIES);
}

/** The protocol's download descriptor (PROTOCOL.md, "The download descriptor"). */
export interface Download {
  url: string;
  final_url: string | null;
  referrer: string | null;
  page_url: string | null;
  filename: string | null;
  mime: string | null;
  size: number | null;
  private: boolean;
  cookies: WireCookie[];
  headers: Record<string, string>;
}

export interface WireCookie {
  name: string;
  value: string;
  domain: string;
  path: string;
  secure: boolean;
  http_only: boolean;
  host_only: boolean;
  expires: number | null;
}

/** Downloads that stay in the browser in v1 (PROTOCOL.md): ones this extension started, ones
 * no longer running, and links Moltrex can't fetch again (`blob:`, `data:`, `file:` …). */
export function catchable(item: Item, ownId: string): boolean {
  if (item.byExtensionId && item.byExtensionId === ownId) return false;
  if (item.state !== undefined && item.state !== "in_progress") return false;
  return /^https?:\/\//i.test(item.url);
}

/** `accept-language` from the browser's language list, as the browser itself sends it. */
export function acceptLanguage(languages: readonly string[]): string {
  return languages
    .slice(0, 10)
    .map((lang, i) => (i === 0 ? lang : `${lang};q=${Math.max(0.1, 1 - i / 10).toFixed(1)}`))
    .join(",");
}

function baseName(path: string | undefined): string {
  if (!path) return "";
  return path.slice(Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\")) + 1);
}
