// SPDX-License-Identifier: GPL-3.0-or-later
// A new link for an expired one (D73): the page opens in a normal window and nothing but a web
// page ever does, the job is awaited until it has its link or half an hour passed, and the page
// behind a download is never a guess.

import { describe, expect, it } from "vitest";
import { BridgeError } from "../src/bridge";
import { AWAIT_MS, type BrowserWindow, NewLinks, pageBehind } from "../src/newlink";
import type { Envelope } from "../src/protocol";

const PAGE = "https://lumen-linux.example/download";
const open = (fields: Record<string, unknown> = {}): Envelope => ({ v: 1, type: "open_page", id: 1, url: PAGE, job: "job-1", ...fields });

class World {
  opened: { url: string; windowId: number | undefined }[] = [];
  last: BrowserWindow | undefined = { id: 1, type: "normal", incognito: false };
  all: BrowserWindow[] = [];
  awaited: Record<string, number> = {};
  now = 1000;
  failOpen = false;

  links(): NewLinks {
    return new NewLinks({
      windows: {
        last: async () => {
          if (this.last === undefined) throw new Error("No window with focus");
          return this.last;
        },
        all: async () => this.all,
      },
      openTab: async (url, windowId) => {
        if (this.failOpen) throw new Error("Tabs cannot be edited right now");
        this.opened.push({ url, windowId });
      },
      store: { get: async () => this.awaited, set: async (next) => void (this.awaited = next) },
      now: () => this.now,
    });
  }
}

describe("open_page", () => {
  it("opens the page in the window used last, and awaits the job's new link", async () => {
    const world = new World();
    const links = world.links();
    expect(await links.any()).toBe(false);
    expect(await links.handle(open())).toEqual({ type: "page_opened", fields: { ok: true } });
    expect(world.opened).toEqual([{ url: PAGE, windowId: 1 }]);
    expect(await world.links().any()).toBe(true); // a background started afresh knows too
  });

  it("never opens it in a private window or an app's own one", async () => {
    const world = new World();
    world.all = [{ id: 5, type: "normal", incognito: true }, { id: 6, type: "normal", incognito: false }];
    for (const last of [{ id: 5, type: "normal", incognito: true }, { id: 9, type: "popup" }, undefined]) {
      world.last = last;
      await world.links().handle(open());
    }
    expect(world.opened.map((o) => o.windowId)).toEqual([6, 6, 6]);
    world.all = [];
    await world.links().handle(open());
    expect(world.opened.at(-1)!.windowId).toBeUndefined(); // only private ones: a new window
  });

  it.each(["javascript:alert(1)", "file:///etc/passwd", "about:config", "data:text/html,x", "not a url", "", 7, null])(
    "refuses to open %s",
    async (url) => {
      const world = new World();
      expect(await world.links().handle(open({ url }))).toEqual({ type: "page_opened", fields: { ok: false } });
      expect(world.opened).toEqual([]);
      expect(world.awaited).toEqual({});
    },
  );

  it("doesn't take any other request", async () => {
    const answer = await new World().links().handle({ v: 1, type: "format_disk", id: 1 });
    expect(answer).toBeInstanceOf(BridgeError);
    expect((answer as BridgeError).code).toBe("unsupported");
  });

  it("still awaits the link when the tab couldn't be opened: Moltrex opens the page another way", async () => {
    const world = new World();
    world.failOpen = true;
    await expect(world.links().handle(open())).rejects.toThrow(); // the bridge answers `failed`
    expect(await world.links().any()).toBe(true);
  });
});

describe("awaiting", () => {
  it("ends when that job has its link, or after half an hour", async () => {
    const world = new World();
    const links = world.links();
    await links.handle(open({ job: "job-1" }));
    await links.handle(open({ job: "job-2" }));
    await links.got("another");
    await links.got(undefined);
    await links.got("job-1");
    expect(Object.keys(world.awaited)).toEqual(["job-2"]);
    world.now += AWAIT_MS - 1;
    expect(await links.any()).toBe(true);
    world.now += 1;
    expect(await links.any()).toBe(false);
  });
});

describe("the page behind a download", () => {
  const SITE = "https://lumen-linux.example/";

  it("is the tab in front when the referrer was cut down to that tab's site", () => {
    expect(pageBehind(SITE, { url: PAGE, incognito: false }, false)).toBe(PAGE);
  });

  it.each([
    ["a full referrer says it already", `${SITE}releases`, PAGE, false],
    ["the tab is another site", SITE, "https://news.example/", false],
    ["no referrer", undefined, PAGE, false],
    ["the tab's address isn't readable", SITE, undefined, false],
    ["the download is from a private window, the tab isn't", SITE, PAGE, true],
    ["a referrer that isn't an address", "about:client", PAGE, false],
  ])("is left out when %s", (_why, referrer, url, incognito) => {
    expect(pageBehind(referrer, { url, incognito: false }, incognito)).toBeNull();
  });
});
