// SPDX-License-Identifier: GPL-3.0-or-later
// "Download link with Moltrex" (D69): what `add` carries, that no catching rule stands in the
// way, that a private window's link never reaches Moltrex while it's set to leave those, and
// that every click ends in a download, by the browser when Moltrex can't take it.

import { describe, expect, it } from "vitest";
import { BridgeError } from "../src/bridge";
import type { BrowserCookie } from "../src/catcher";
import { type Clicked, LinkMenu, MENU_ID, type Tab } from "../src/linkmenu";
import type { Why } from "../src/notice";
import type { Envelope, Welcome } from "../src/protocol";
import { DEFAULT_RULES, type Rules } from "../src/rules";

const LINK = "https://lumen-linux.example/get/SHA256SUMS";
const PAGE = "https://lumen-linux.example/download";
const CLICK: Clicked = { menuItemId: MENU_ID, linkUrl: LINK, pageUrl: PAGE };
const TAB: Tab = { id: 4, index: 2, windowId: 1, url: PAGE, incognito: false };

function cookie(name: string, domain: string): BrowserCookie {
  return {
    name, value: `${name}-value`, domain, path: "/", secure: true, httpOnly: true, hostOnly: false,
    session: true,
  };
}

class World {
  sent: { type: string; fields: Record<string, unknown>; start: boolean | undefined }[] = [];
  opened: boolean[] = [];
  browserDownloads: { url: string; tab: Tab }[] = [];
  fallbacks: Why[] = [];
  rules: Rules = { ...DEFAULT_RULES };
  features = ["catch", "add", "rules", "status"];
  reply: Record<string, unknown> | BridgeError = { added: ["job-1"], failed: [] };
  jar = new Map<string, BrowserCookie[]>([[LINK, [cookie("session", ".lumen-linux.example")]]]);
  cookieStores: (string | undefined)[] = [];

  menu(): LinkMenu {
    return new LinkMenu({
      bridge: {
        open: async ({ start }) => {
          this.opened.push(start === true);
          if (this.reply instanceof BridgeError) throw this.reply;
          return { protocol: 1, app_version: "0.4.0", features: this.features, rules: null } as Welcome;
        },
        request: async (type, fields = {}, options = {}) => {
          this.sent.push({ type, fields, start: options.start });
          if (this.reply instanceof BridgeError) throw this.reply;
          return { v: 1, type: "added", re: 2, ...this.reply } as Envelope;
        },
      },
      rules: { get: async () => this.rules },
      cookies: async (url, item) => {
        this.cookieStores.push(item.cookieStoreId);
        return this.jar.get(url) ?? [];
      },
      headers: () => ({ "user-agent": "Firefox/161.0", "accept-language": "en-GB" }),
      browserDownload: async (url, tab) => void this.browserDownloads.push({ url, tab }),
      onFallback: (why) => void this.fallbacks.push(why),
    });
  }
}

describe("the right-click menu", () => {
  it("sends the link to Moltrex with its own cookies and the page as referrer", async () => {
    const world = new World();
    const outcome = await world.menu().onClicked(CLICK, TAB);
    expect(outcome).toEqual({ taken: true, job: "job-1" });
    expect(world.opened).toEqual([true]); // the user asked: Moltrex may be started for it
    expect(world.sent).toHaveLength(1);
    const { type, fields, start } = world.sent[0]!;
    expect([type, start]).toEqual(["add", true]);
    expect(fields.downloads).toEqual([{
      url: LINK, final_url: null, referrer: PAGE, page_url: PAGE, filename: null, mime: null,
      size: null, private: false,
      cookies: [{ name: "session", value: "session-value", domain: ".lumen-linux.example", path: "/",
                  secure: true, http_only: true, host_only: false, expires: null }],
      headers: { "user-agent": "Firefox/161.0", "accept-language": "en-GB" },
    }]);
    expect(world.browserDownloads).toEqual([]);
  });

  it("ignores every catching rule: the user chose Moltrex for this link", async () => {
    const world = new World();
    world.rules = {
      ...DEFAULT_RULES, when: "leave", skip_types: ["txt"], min_size: 1 << 30,
      sites: [{ site: "lumen-linux.example", mode: "never" }],
    };
    expect(await world.menu().onClicked(CLICK, TAB)).toEqual({ taken: true, job: "job-1" });
  });

  it("uses a frame's address as the referrer when the link was in one", async () => {
    const world = new World();
    await world.menu().onClicked({ ...CLICK, frameUrl: "https://mirrors.example/list" }, TAB);
    const [download] = world.sent[0]!.fields.downloads as Record<string, unknown>[];
    expect(download!.referrer).toBe("https://mirrors.example/list");
    expect(download!.page_url).toBe(PAGE);
  });

  it("reads cookies from the tab's own store (a Firefox container)", async () => {
    const world = new World();
    await world.menu().onClicked(CLICK, { ...TAB, cookieStoreId: "firefox-container-2" });
    expect(world.cookieStores).toEqual(["firefox-container-2"]);
  });

  it("leaves a private window's link to the browser, telling Moltrex nothing", async () => {
    const world = new World();
    const tab = { ...TAB, incognito: true };
    expect(await world.menu().onClicked(CLICK, tab)).toEqual({ taken: false, reason: "private" });
    expect(world.opened).toEqual([]);
    expect(world.sent).toEqual([]);
    expect(world.cookieStores).toEqual([]); // not even its cookies were read
    expect(world.browserDownloads).toEqual([{ url: LINK, tab }]);
    expect(world.fallbacks).toEqual([{ kind: "private" }]); // said once, by notice.ts
  });

  it("sends a private window's link once Moltrex takes those", async () => {
    const world = new World();
    world.rules = { ...DEFAULT_RULES, private_windows: true };
    await world.menu().onClicked(CLICK, { ...TAB, incognito: true });
    const [download] = world.sent[0]!.fields.downloads as Record<string, unknown>[];
    expect(download!.private).toBe(true);
  });

  it("lets the browser download it when Moltrex can't be reached", async () => {
    const world = new World();
    world.reply = new BridgeError("not_running", "Moltrex isn't running.");
    expect(await world.menu().onClicked(CLICK, TAB)).toEqual({ taken: false, reason: "unreachable" });
    expect(world.browserDownloads.map((d) => d.url)).toEqual([LINK]);
    expect(world.fallbacks).toEqual([{ kind: "bridge", code: "not_running", message: "Moltrex isn't running." }]);
  });

  it("lets the browser download it when Moltrex turns it down, with Moltrex's reason", async () => {
    const world = new World();
    world.reply = { added: [], failed: [{ url: LINK, message: "Moltrex can't download ftp links." }] };
    expect(await world.menu().onClicked(CLICK, TAB)).toEqual({ taken: false, reason: "refused" });
    expect(world.fallbacks).toEqual([{ kind: "refused", message: "Moltrex can't download ftp links." }]);
    expect(world.browserDownloads).toHaveLength(1);
  });

  it("never sends `add` to a Moltrex that didn't list it", async () => {
    const world = new World();
    world.features = ["catch", "rules", "status"];
    expect(await world.menu().onClicked(CLICK, TAB)).toEqual({ taken: false, reason: "old_app" });
    expect(world.sent).toEqual([]);
    expect(world.browserDownloads).toHaveLength(1);
    expect(world.fallbacks).toEqual([{ kind: "old_app" }]);
  });

  it("leaves links Moltrex can't fetch again to the browser", async () => {
    const world = new World();
    const blob = "blob:https://lumen-linux.example/6f1c";
    expect(await world.menu().onClicked({ ...CLICK, linkUrl: blob }, TAB))
      .toEqual({ taken: false, reason: "unsupported" });
    expect(world.opened).toEqual([]);
    expect(world.browserDownloads.map((d) => d.url)).toEqual([blob]);
    expect(world.fallbacks).toEqual([]); // nothing went wrong: Moltrex can't fetch those
  });

  it("does nothing for another entry, or without a link", async () => {
    const world = new World();
    expect(await world.menu().onClicked({ ...CLICK, menuItemId: "other" }, TAB)).toBeNull();
    expect(await world.menu().onClicked({ menuItemId: MENU_ID }, TAB)).toBeNull();
    expect(world.sent).toEqual([]);
    expect(world.browserDownloads).toEqual([]);
  });
});
