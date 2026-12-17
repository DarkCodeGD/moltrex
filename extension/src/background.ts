// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's background: an event page in Firefox, a service worker in Chromium. It holds
// the one Bridge to Moltrex and the Catcher, and gives the catcher the real browser APIs.
// Listeners are added at the top level, as MV3 needs: a script woken by a download must find
// its listener registered before the event is handed over.

import { Bridge, BridgeError } from "./bridge";
import { Bypass, fromContentScript, isBypassMessage } from "./bypass";
import { type BrowserCookie, Catcher, type Item, acceptLanguage } from "./catcher";
import { LINK_PATTERNS, LinkMenu, MENU_ID, MENU_TITLE, type Tab } from "./linkmenu";
import { type Why, browserNotices } from "./notice";
import { PageService, asPageRequest, fromOwnPage } from "./pages/service";
import type { Browser } from "./protocol";
import { NewLinks, pageBehind } from "./newlink";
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
  /** Every new copy goes through here, whoever brought it (a welcome, a push, the options
   * page's own change), so the right-click entry follows at once (D72). */
  async set(next: Rules): Promise<void> {
    const menuChanged = rulesCache?.context_menu !== next.context_menu;
    rulesCache = next;
    await chrome.storage.local.set({ rules: next });
    if (menuChanged) showMenu(next.context_menu);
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
  // Stay connected while Moltrex runs, so a change made in its window reaches this browser at
  // once (D72). Moltrex quitting still ends the session.
  idleMs: null,
  onWelcome: (welcome) => keepRules(welcome.rules),
  onEvent: (message) => {
    if (message.type === "rules") keepRules(message.rules);
  },
  onRequest: (message) => newLinks.handle(message),
});

// --- a new link for a download whose link expired (D73) -------------------------------------------

const newLinks = new NewLinks({
  windows: {
    last: () => chrome.windows.getLastFocused(),
    all: () => chrome.windows.getAll(),
  },
  async openTab(url: string, windowId: number | undefined): Promise<void> {
    if (windowId === undefined) {
      await chrome.windows.create({ url, focused: true });
      return;
    }
    await chrome.tabs.create({ url, windowId, active: true });
    await chrome.windows.update(windowId, { focused: true });
  },
  store: {
    async get(): Promise<Record<string, number>> {
      const { awaited } = await chrome.storage.session.get("awaited");
      return typeof awaited === "object" && awaited !== null ? (awaited as Record<string, number>) : {};
    },
    async set(awaited: Record<string, number>): Promise<void> {
      await chrome.storage.session.set({ awaited });
    },
  },
});

/** The page behind a download whose referrer was cut down to its site. */
async function page(item: Item): Promise<string | null> {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return pageBehind(item.referrer, tab, item.incognito === true);
}

/** Fresh rules, if Moltrex is running: connect without starting it. The welcome brings them. */
async function freshRules(): Promise<void> {
  if (bridge.connected) return;
  try {
    await bridge.open({ start: false });
  } catch {
    // not running, or not installed: the cached copy stands
  }
}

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

const headers = (): Record<string, string> => ({
  "user-agent": navigator.userAgent,
  "accept-language": acceptLanguage(navigator.languages),
});

// Saying why the browser kept a download, once per reason (D71).
const notices = browserNotices();
const tell = (why: Why): void => void notices.tell(why);

// The bypass key's one-shot (D70): armed by content.ts, used up by the next download.
const bypass = new Bypass({
  async get(): Promise<number> {
    const { bypassUntil } = await chrome.storage.session.get("bypassUntil");
    return typeof bypassUntil === "number" ? bypassUntil : 0;
  },
  async set(until: number): Promise<void> {
    await chrome.storage.session.set({ bypassUntil: until });
  },
});

const catcher = new Catcher({
  bridge,
  bypass,
  refresh: freshRules,
  page,
  newLinks,
  onFallback: tell,
  downloads: {
    pause: (id) => chrome.downloads.pause(id),
    resume: (id) => chrome.downloads.resume(id),
    cancel: (id) => chrome.downloads.cancel(id),
    erase: (query) => chrome.downloads.erase(query),
    find: async (id) => (await chrome.downloads.search({ id }))[0] as Item | undefined,
  },
  cookies,
  rules,
  paused,
  headers,
  ownId: chrome.runtime.id,
  log: (message) => console.info(`Moltrex: ${message}`),
});

// --- "Download link with Moltrex" in the right-click menu (D69) -------------------------------------

/** The browser's own download of a link Moltrex didn't take. A private window's stays private:
 * Firefox downloads it in private mode, and Chromium, whose background can only download into
 * the normal profile, opens the link beside the tab in that same private window instead. Either
 * way it's this extension's download, which the catcher never catches. */
async function browserDownload(url: string, tab: Tab): Promise<void> {
  if (tab.incognito !== true) {
    await chrome.downloads.download({ url });
  } else if (browserFamily === "firefox") {
    await chrome.downloads.download({ url, incognito: true } as chrome.downloads.DownloadOptions);
  } else {
    await chrome.tabs.create({ url, windowId: tab.windowId, index: (tab.index ?? -2) + 1, active: false });
  }
}

const linkMenu = new LinkMenu({
  bridge,
  rules,
  cookies: (url, item) => cookies(url, item),
  headers,
  browserDownload,
  onFallback: tell,
  log: (message) => console.info(`Moltrex: ${message}`),
});

/** The entry itself. Made afresh when the extension is installed or the browser starts (both
 * browsers keep it meanwhile, also while the background sleeps), shown as the rules say. */
async function makeMenu(): Promise<void> {
  const { context_menu: visible } = await rules.get();
  await chrome.contextMenus.removeAll();
  chrome.contextMenus.create(
    { id: MENU_ID, title: MENU_TITLE, contexts: ["link"], targetUrlPatterns: LINK_PATTERNS, visible },
    () => void chrome.runtime.lastError, // a race with another start made it already: fine
  );
}

function showMenu(visible: boolean): void {
  chrome.contextMenus.update(MENU_ID, { visible }, () => void chrome.runtime.lastError);
}

chrome.runtime.onInstalled.addListener(() => void makeMenu());
chrome.runtime.onStartup.addListener(() => void makeMenu());
chrome.contextMenus.onClicked.addListener((info, tab) => {
  void linkMenu.onClicked(info, tab).then((outcome) => {
    if (outcome?.taken === true) void newLinks.got(outcome.job);
  });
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
  if (isBypassMessage(message)) {
    if (fromContentScript(sender, chrome.runtime.id)) void bypass.arm();
    return false;
  }
  const request = asPageRequest(message);
  if (request === null || !fromOwnPage(sender, chrome.runtime.id, chrome.runtime.getURL(""))) return false;
  void pages.handle(request).then(sendResponse);
  return true; // the answer comes later
});

chrome.downloads.onCreated.addListener((item) => void catcher.onCreated(item as Item));
void freshRules(); // the browser started, or the background woke: catch up with Moltrex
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
