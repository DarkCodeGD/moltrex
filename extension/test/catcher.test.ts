// SPDX-License-Identifier: GPL-3.0-or-later
// Catching (D57, D65): which downloads are touched at all, what `catch` carries (only the
// download's own cookies), what each answer does to the browser's copy, `withdraw` when the
// user cancels in the browser, and no download left paused for good.

import { describe, expect, it } from "vitest";
import { BridgeError } from "../src/bridge";
import { type BrowserCookie, Catcher, type CatcherDeps, type Item, acceptLanguage, catchable } from "../src/catcher";
import type { Why } from "../src/notice";
import type { Envelope } from "../src/protocol";
import { DEFAULT_RULES, type Rules } from "../src/rules";

const OWN_ID = "moltrex@darkcodegd.github.io";

const ISO: Item = {
  id: 7,
  url: "https://lumen-linux.example/get/Lumen-KDE-Live-x86_64-44.iso",
  finalUrl: "https://mirror.lumen-linux.example/44/Lumen-KDE-Live-x86_64-44.iso",
  referrer: "https://lumen-linux.example/download",
  filename: "/home/me/Downloads/Lumen-KDE-Live-x86_64-44.iso",
  mime: "application/x-iso9660-image",
  totalBytes: 2_400_000_000,
  incognito: false,
  state: "in_progress",
};

function cookie(name: string, domain: string, extra: Partial<BrowserCookie> = {}): BrowserCookie {
  return {
    name, value: `${name}-value`, domain, path: "/", secure: true, httpOnly: true, hostOnly: true,
    session: false, expirationDate: 1_798_761_600.7, ...extra,
  };
}

/** The browser and Moltrex, as the catcher sees them. */
class World {
  calls: string[] = [];
  sent: { type: string; fields: Record<string, unknown> }[] = [];
  notified: { type: string; fields: Record<string, unknown> }[] = [];
  paused = new Set<number>();
  rules: Rules = { ...DEFAULT_RULES, rev: 3 };
  jar = new Map<string, BrowserCookie[]>();
  failPause = false;
  /** The browser's own copy of each item, as `find` reads it later (Firefox learns sizes late). */
  later = new Map<number, Item>();
  private replies: ((reply: Envelope | BridgeError) => void)[] = [];
  private nextId = 1;
  /** What `get_rules` answers. */
  appRules: Rules = { ...DEFAULT_RULES, rev: 3 };

  deps(): CatcherDeps {
    return {
      bridge: {
        request: (type, fields = {}, options = {}) => {
          if (type === "get_rules") return Promise.resolve({ v: 1, type: "rules", re: 99, rules: this.appRules });
          this.sent.push({ type, fields });
          const id = this.nextId++;
          options.onSent?.(id);
          return new Promise<Envelope>((resolve, reject) => {
            this.replies.push((r) => (r instanceof BridgeError ? reject(r) : resolve(r)));
          });
        },
        notify: (type, fields = {}) => {
          this.notified.push({ type, fields });
          return true;
        },
      },
      downloads: {
        pause: async (id) => {
          if (this.failPause) throw new Error("Download must be in progress");
          this.calls.push(`pause ${id}`);
        },
        resume: async (id) => void this.calls.push(`resume ${id}`),
        cancel: async (id) => void this.calls.push(`cancel ${id}`),
        erase: async (query) => void this.calls.push(`erase ${query.id}`),
        find: async (id) => this.later.get(id),
      },
      cookies: async (url) => this.jar.get(url) ?? [],
      rules: { get: async () => this.rules, set: async (r) => void (this.rules = r) },
      paused: {
        add: async (id) => void this.paused.add(id),
        remove: async (id) => void this.paused.delete(id),
        all: async () => [...this.paused],
      },
      headers: () => ({ "user-agent": "Firefox/161.0", "accept-language": "en-GB,en;q=0.9" }),
      ownId: OWN_ID,
    };
  }

  /** Moltrex answers the oldest open catch. */
  answer(reply: Record<string, unknown> | BridgeError): void {
    const next = this.replies.shift();
    if (next === undefined) throw new Error("no catch is waiting");
    next(reply instanceof BridgeError ? reply : { v: 1, re: 1, ...reply } as Envelope);
  }

  async untilSent(count = 1): Promise<void> {
    for (let i = 0; i < 100 && this.sent.length < count; i++) await new Promise((r) => setTimeout(r, 0));
    expect(this.sent.length).toBe(count);
  }
}

function setUp(): { world: World; catcher: Catcher } {
  const world = new World();
  return { world, catcher: new Catcher(world.deps()) };
}

describe("which downloads are caught", () => {
  it.each([
    ["one this extension started", { byExtensionId: OWN_ID }, false],
    ["one another extension started", { byExtensionId: "someone-else" }, true],
    ["one that already finished", { state: "complete" }, false],
    ["a blob: link", { url: "blob:https://x.example/0f1e" }, false],
    ["a data: link", { url: "data:text/plain,hi" }, false],
    ["an http link", { url: "http://x.example/f.iso" }, true],
  ])("%s", (_why, change, caught) => {
    expect(catchable({ ...ISO, ...change }, OWN_ID)).toBe(caught);
  });

  it("leaves a download the rules leave without even pausing it", async () => {
    const { world, catcher } = setUp();
    await catcher.onCreated({ ...ISO, totalBytes: 10 }); // under the minimum size
    expect(world.calls).toEqual([]);
    expect(world.sent).toEqual([]);
  });

  it("leaves a download the bypass key started untouched, and only that one (D70)", async () => {
    const world = new World();
    let armed = true;
    const catcher = new Catcher({
      ...world.deps(),
      bypass: { take: async () => armed && !(armed = false) },
    });
    await catcher.onCreated(ISO);
    expect(world.calls).toEqual([]); // not even paused
    expect(world.sent).toEqual([]);
    void catcher.onCreated({ ...ISO, id: 8 }); // the next one is caught as usual
    await world.untilSent();
  });

  it("judges with the rules a refresh just brought, not a stale copy (D72)", async () => {
    const world = new World();
    const catcher = new Catcher({
      ...world.deps(),
      refresh: async () => void (world.rules = { ...world.rules, when: "leave" }), // changed in Moltrex
    });
    await catcher.onCreated(ISO);
    expect(world.calls).toEqual([]);
    expect(world.sent).toEqual([]);
  });

  describe("while Moltrex waits for a new link (D73)", () => {
    const awaiting = (world: World, any = true) => {
      const got: unknown[] = [];
      const catcher = new Catcher({ ...world.deps(), newLinks: { any: async () => any, got: async (job) => void got.push(job) } });
      return { catcher, got };
    };

    it("asks Moltrex even about a download the rules would leave, and says which job got it", async () => {
      const world = new World();
      world.rules = { ...world.rules, when: "leave", min_size: 10 * 1024 ** 4 };
      const { catcher, got } = awaiting(world);
      const caught = catcher.onCreated(ISO);
      await world.untilSent();
      world.answer({ type: "caught", decision: "moltrex", job: "job-7", rules_rev: world.rules.rev });
      await caught;
      expect(world.calls).toEqual(["pause 7", "cancel 7", "erase 7"]);
      expect(got).toEqual(["job-7"]);
    });

    it("never tells Moltrex about a private window's download all the same", async () => {
      const world = new World();
      const { catcher } = awaiting(world);
      await catcher.onCreated({ ...ISO, incognito: true });
      expect(world.calls).toEqual([]);
      expect(world.sent).toEqual([]);
    });

    it("leaves what the rules leave once nothing is waited for", async () => {
      const world = new World();
      world.rules = { ...world.rules, when: "leave" };
      const { catcher } = awaiting(world, false);
      await catcher.onCreated(ISO);
      expect(world.calls).toEqual([]);
    });
  });

  it("sends the page it was clicked on, and goes on without one when the tab can't be read", async () => {
    for (const [page, sent] of [
      [async () => "https://lumen-linux.example/download", "https://lumen-linux.example/download"],
      [async () => { throw new Error("no tab"); }, null],
    ] as const) {
      const world = new World();
      const catcher = new Catcher({ ...world.deps(), page });
      void catcher.onCreated(ISO);
      await world.untilSent();
      expect((world.sent[0]!.fields.download as { page_url: unknown }).page_url).toBe(sent);
    }
  });

  describe("a download listed before its size was known (Firefox)", () => {
    const UNSIZED: Item = { ...ISO, totalBytes: -1, fileSize: 0 };

    it("watches for the size before pausing, and leaves a small one to the browser", async () => {
      const { world, catcher } = setUp();
      world.rules = { ...world.rules, min_size: 10 * 1024 * 1024 * 1024 }; // "skip" under 10 GiB
      world.later.set(ISO.id, { ...UNSIZED, totalBytes: 2_900_000_000 });
      await catcher.onCreated(UNSIZED);
      expect(world.sent).toEqual([]); // never asked about
      expect(world.calls).toEqual([]); // never even paused
      expect(world.paused.size).toBe(0);
    });

    it("sends a big one with its size", async () => {
      const { world, catcher } = setUp();
      world.later.set(ISO.id, { ...UNSIZED, totalBytes: 2_400_000_000 });
      void catcher.onCreated(UNSIZED);
      await world.untilSent();
      expect((world.sent[0]!.fields.download as { size: number }).size).toBe(2_400_000_000);
    });

    it("sends it with no size when the server never says", async () => {
      const { world, catcher } = setUp();
      void catcher.onCreated(UNSIZED);
      for (let i = 0; i < 40 && world.sent.length === 0; i++) await new Promise((r) => setTimeout(r, 25));
      expect((world.sent[0]!.fields.download as { size: unknown }).size).toBeNull();
    });
  });

  it("lets the browser keep one it can't pause (it finished first)", async () => {
    const { world, catcher } = setUp();
    world.failPause = true;
    await catcher.onCreated(ISO);
    expect(world.sent).toEqual([]);
    expect(world.paused.size).toBe(0);
  });
});

describe("a catch", () => {
  it("pauses the browser's copy and sends the download with only its own cookies", async () => {
    const { world, catcher } = setUp();
    world.jar.set(ISO.url, [cookie("session", "lumen-linux.example"), cookie("lang", ".lumen-linux.example", { hostOnly: false, session: true })]);
    world.jar.set(ISO.finalUrl!, [cookie("lang", ".lumen-linux.example", { hostOnly: false, session: true }), cookie("cdn", "mirror.lumen-linux.example")]);
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    expect(world.calls).toEqual(["pause 7"]);
    expect(world.paused).toEqual(new Set([7]));
    const { download } = world.sent[0]!.fields as { download: Record<string, unknown> };
    expect(download).toMatchObject({
      url: ISO.url,
      final_url: ISO.finalUrl,
      referrer: ISO.referrer,
      filename: "Lumen-KDE-Live-x86_64-44.iso", // the name, never the browser's folder
      size: 2_400_000_000,
      private: false,
      headers: { "user-agent": "Firefox/161.0", "accept-language": "en-GB,en;q=0.9" },
    });
    expect(download.cookies).toEqual([
      { name: "session", value: "session-value", domain: "lumen-linux.example", path: "/", secure: true, http_only: true, host_only: true, expires: 1_798_761_600 },
      { name: "lang", value: "lang-value", domain: ".lumen-linux.example", path: "/", secure: true, http_only: true, host_only: false, expires: null },
      { name: "cdn", value: "cdn-value", domain: "mirror.lumen-linux.example", path: "/", secure: true, http_only: true, host_only: true, expires: 1_798_761_600 },
    ]); // each once, though both addresses had "lang"
    world.answer({ type: "caught", decision: "browser", reason: "user", rules_rev: 3 });
    await done;
  });

  it("hands it to Moltrex: the browser's copy is cancelled and leaves the list", async () => {
    const { world, catcher } = setUp();
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    world.answer({ type: "caught", decision: "moltrex", job: "4f9d", rules_rev: 3 });
    await done;
    expect(world.calls).toEqual(["pause 7", "cancel 7", "erase 7"]);
    expect(world.paused.size).toBe(0);
  });

  it.each([
    ["the user said no", { type: "caught", decision: "browser", reason: "user", rules_rev: 3 }],
    ["a reason it doesn't know", { type: "caught", decision: "browser", reason: "new-reason", rules_rev: 3 }],
    ["a decision it doesn't know", { type: "caught", decision: "maybe", rules_rev: 3 }],
    ["Moltrex isn't running", new BridgeError("not_running", "Moltrex isn't running.")],
    ["the line dropped", new BridgeError("unreachable", "Moltrex closed the connection.")],
  ])("resumes the browser's copy when %s", async (_why, reply) => {
    const { world, catcher } = setUp();
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    world.answer(reply);
    await done;
    expect(world.calls).toEqual(["pause 7", "resume 7"]);
    expect(world.paused.size).toBe(0);
  });

  it("fetches the rules again when the answer says they changed", async () => {
    const { world, catcher } = setUp();
    world.appRules = { ...DEFAULT_RULES, rev: 4, when: "take" };
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    world.answer({ type: "caught", decision: "moltrex", job: "4f9d", rules_rev: 4 });
    await done;
    expect(world.rules).toEqual(world.appRules);
  });
});

describe("saying why the browser kept it (D71)", () => {
  function reported(): { world: World; catcher: Catcher; whys: Why[] } {
    const world = new World();
    const whys: Why[] = [];
    return { world, whys, catcher: new Catcher({ ...world.deps(), onFallback: (why) => void whys.push(why) }) };
  }

  it("when Moltrex can't be reached", async () => {
    const { world, catcher, whys } = reported();
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    world.answer(new BridgeError("unreachable", "Specified native messaging host not found."));
    await done;
    expect(whys).toEqual([{ kind: "bridge", code: "unreachable", message: "Specified native messaging host not found." }]);
  });

  it("when something went wrong in Moltrex, or it gave a reason this extension doesn't know", async () => {
    for (const reason of ["failed", "something-new"]) {
      const { world, catcher, whys } = reported();
      const done = catcher.onCreated(ISO);
      await world.untilSent();
      world.answer({ type: "caught", decision: "browser", reason, rules_rev: 3 });
      await done;
      expect(whys).toEqual([{ kind: "failed" }]);
    }
  });

  it("not for the user's own no, a rule, a withdrawal or a link Moltrex can't fetch", async () => {
    for (const reason of ["user", "rule", "withdrawn", "unsupported"]) {
      const { world, catcher, whys } = reported();
      const done = catcher.onCreated(ISO);
      await world.untilSent();
      world.answer({ type: "caught", decision: "browser", reason, rules_rev: 3 });
      await done;
      expect(whys).toEqual([]);
    }
  });
});

describe("the user cancelling in the browser", () => {
  it("withdraws the question, and the browser's copy is left alone", async () => {
    const { world, catcher } = setUp();
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    catcher.onChanged({ id: 7, state: { current: "interrupted" }, error: { current: "USER_CANCELED" } });
    expect(world.notified).toEqual([{ type: "withdraw", fields: { catch: 1 } }]);
    world.answer({ type: "caught", decision: "browser", reason: "withdrawn", rules_rev: 3 });
    await done;
    expect(world.calls).toEqual(["pause 7"]); // not resumed: it's cancelled
  });

  it("before the catch went out: Moltrex never hears of it", async () => {
    const world = new World();
    let release!: () => void;
    const slowJar = new Promise<void>((r) => (release = r));
    const deps = world.deps();
    const slow = new Catcher({ ...deps, cookies: async () => (await slowJar, []) });
    const done = slow.onCreated(ISO);
    await new Promise((r) => setTimeout(r, 0));
    slow.onChanged({ id: 7, state: { current: "interrupted" } });
    release();
    await done;
    expect(world.sent).toEqual([]);
    expect(world.calls).toEqual(["pause 7"]);
  });

  it("while Moltrex was still being reached: withdrawn the moment the catch goes out", async () => {
    const world = new World();
    let connected!: () => void;
    const reaching = new Promise<void>((r) => (connected = r));
    const deps = world.deps();
    const slowBridge: CatcherDeps["bridge"] = {
      request: async (type, fields, options) => {
        await reaching; // the session opening: hello, welcome
        return deps.bridge.request(type, fields, options);
      },
      notify: deps.bridge.notify,
    };
    const catcher = new Catcher({ ...deps, bridge: slowBridge });
    const done = catcher.onCreated(ISO);
    await new Promise((r) => setTimeout(r, 0));
    catcher.onChanged({ id: 7, state: { current: "interrupted" } }); // no catch id yet
    expect(world.notified).toEqual([]);
    connected();
    await world.untilSent();
    expect(world.notified).toEqual([{ type: "withdraw", fields: { catch: 1 } }]);
    world.answer({ type: "caught", decision: "browser", reason: "withdrawn", rules_rev: 3 });
    await done;
    expect(world.calls).toEqual(["pause 7"]);
  });

  it("ignores changes to downloads it isn't holding, and its own cancel", async () => {
    const { world, catcher } = setUp();
    catcher.onChanged({ id: 99, state: { current: "interrupted" } });
    const done = catcher.onCreated(ISO);
    await world.untilSent();
    world.answer({ type: "caught", decision: "moltrex", job: "4f9d", rules_rev: 3 });
    await done;
    catcher.onChanged({ id: 7, state: { current: "interrupted" } }); // the cancel above
    expect(world.notified).toEqual([]);
  });
});

describe("never paused for good", () => {
  it("a restarted script resumes what an earlier run paused and never settled", async () => {
    const { world, catcher } = setUp();
    world.paused = new Set([3, 4]);
    await catcher.recover();
    expect(world.calls.sort()).toEqual(["resume 3", "resume 4"]);
    expect(world.paused.size).toBe(0);
  });
});

it("builds accept-language the way the browser does", () => {
  expect(acceptLanguage(["en-GB", "en", "nl"])).toBe("en-GB,en;q=0.9,nl;q=0.8");
  expect(acceptLanguage([])).toBe("");
});
