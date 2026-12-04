// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's background: an event page in Firefox, a service worker in Chromium. It holds
// the one Bridge to Moltrex and the Catcher, and gives the catcher the real browser APIs.
// Listeners are added at the top level, as MV3 needs: a script woken by a download must find
// its listener registered before the event is handed over.

import { Bridge, BridgeError } from "./bridge";
import { type BrowserCookie, Catcher, type Item, acceptLanguage } from "./catcher";
import { PageService, asPageRequest, fromOwnPage } from "./pages/service";
import type { Browser } from "./protocol";
import { DEFAULT_RULES, type Rules, type When, asRules } from "./rules";

const browserFamily: Browser = navigator.userAgent.includes("Firefox") ? "firefox" : "chromium";

// --- the cached rules (D58): storage.local, so a woken script decides at once -------------------

let rulesCache: Rules | null = null;

const rules = {
  async get(): Promise<Rules> {
    if (rulesCache === null) {
      const stored = await chrome.storage.local.get("rules");
      rulesCache = asRules(stored.rules) ?? { ...DEFAULT_RULES };
    }
    return rulesCache;
  },
  async set(next: Rules): Promise<void> {
    rulesCache = next;
    await chrome.storage.local.set({ rules: next });
  },
};

function keepRules(value: unknown): void {
  const next = asRules(value);
  if (next !== null) void rules.set(next);
}

export const bridge = new Bridge({
  connect: (host) => chrome.runtime.connectNative(host),
  lastError: () => chrome.runtime.lastError?.message,
  browser: browserFamily,
  version: chrome.runtime.getManifest().version,
  onWelcome: (welcome) => keepRules(welcome.rules),
  onEvent: (message) => {
    if (message.type === "rules") keepRules(message.rules);
  },
});

// --- downloads paused and not yet settled: storage.session outlives the script, not the browser --

const paused = {
  async all(): Promise<number[]> {
    const stored = await chrome.storage.session.get("paused");
    return Array.isArray(stored.paused) ? (stored.paused as unknown[]).filter(Number.isSafeInteger) as number[] : [];
  },
  async add(id: number): Promise<void> {
    const ids = new Set(await paused.all()).add(id);
    await chrome.storage.session.set({ paused: [...ids] });
  },
  async remove(id: number): Promise<void> {
    const ids = (await paused.all()).filter((other) => other !== id);
    await chrome.storage.session.set({ paused: ids });
  },
};

async function cookies(url: string, item: Item): Promise<BrowserCookie[]> {
  const query: chrome.cookies.GetAllDetails & { firstPartyDomain?: null } = { url };
  if (browserFamily === "firefox") {
    if (item.cookieStoreId) query.storeId = item.cookieStoreId;
    query.firstPartyDomain = null; // all of them, also with first-party isolation on
  } else if (item.incognito) {
    query.storeId = "1"; // Chromium's incognito cookie store
  }
  return (await chrome.cookies.getAll(query)) as BrowserCookie[];
}

const catcher = new Catcher({
  bridge,
  downloads: {
    pause: (id) => chrome.downloads.pause(id),
    resume: (id) => chrome.downloads.resume(id),
    cancel: (id) => chrome.downloads.cancel(id),
    erase: (query) => chrome.downloads.erase(query),
  },
  cookies,
  rules,
  paused,
  headers: () => ({
    "user-agent": navigator.userAgent,
    "accept-language": acceptLanguage(navigator.languages),
  }),
  ownId: chrome.runtime.id,
  log: (message) => console.info(`Moltrex: ${message}`),
});

// --- the toolbar popup and the options page ask through here (pages/service.ts, D58) ----------

const pages = new PageService({
  bridge,
  rules,
  remembered: {
    async get(): Promise<When | null> {
      const { catchWhen } = await chrome.storage.local.get("catchWhen");
      return catchWhen === "ask" || catchWhen === "take" ? catchWhen : null;
    },
    async set(when: When): Promise<void> {
      await chrome.storage.local.set({ catchWhen: when });
    },
  },
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const request = asPageRequest(message);
  if (request === null || !fromOwnPage(sender, chrome.runtime.id, chrome.runtime.getURL(""))) return false;
  void pages.handle(request).then(sendResponse);
  return true; // the answer comes later
});

chrome.downloads.onCreated.addListener((item) => void catcher.onCreated(item as Item));
chrome.downloads.onChanged.addListener((change) => catcher.onChanged(change));
void catcher.recover();

/** Dev builds only: say hello once, never starting Moltrex, so `npm run dev:*` shows at once
 * whether this browser reaches the app. Release builds drop this code entirely. */
async function devProbe(): Promise<void> {
  try {
    const welcome = await bridge.open({ start: false });
    console.info(`Moltrex dev: connected to Moltrex ${welcome.app_version} (protocol ${welcome.protocol}).`);
  } catch (error) {
    const why = error instanceof BridgeError ? `${error.code}: ${error.message}` : String(error);
    console.warn(`Moltrex dev: no connection to Moltrex (${why})`);
  }
}

if (__DEV__) void devProbe();
