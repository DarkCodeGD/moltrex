// SPDX-License-Identifier: GPL-3.0-or-later
// The toolbar popup and the options page (D58): what they show (pages/model.ts) and what the
// background does for them (pages/service.ts), with a fake Moltrex behind a fake bridge.

import { describe, expect, it } from "vitest";
import { BridgeError } from "../src/bridge";
import {
  asStatus, bytesFromMegabytes, catchLine, cleanSite, cleanType, connectionOf, downloadLine, eta,
  megabytes, popupRows, siteChoice, siteLine, sitesWith, size, speed, tabSite, whenForCatching,
} from "../src/pages/model";
import { PageService, asPageRequest, fromOwnPage } from "../src/pages/service";
import type { Envelope, Welcome } from "../src/protocol";
import { DEFAULT_RULES, type Rules, type When } from "../src/rules";

const rules = (extra: Partial<Rules> = {}): Rules => ({ ...DEFAULT_RULES, rev: 4, ...extra });
const MIB = 1024 * 1024;

describe("the connection, in the user's words", () => {
  it("tells not running from not installed", () => {
    expect(connectionOf("not_running", "Moltrex isn't running.")).toBe("stopped");
    expect(connectionOf("unreachable", "Specified native messaging host not found.")).toBe("missing"); // Chrome
    expect(connectionOf("unreachable", "No such native application io.github.darkcodegd.moltrex")).toBe("missing"); // Firefox
    expect(connectionOf("unreachable", "Access to the specified native messaging host is forbidden.")).toBe("missing");
    expect(connectionOf("unreachable", "Native host has exited.")).toBe("stopped");
  });
});

describe("this tab's site", () => {
  it("is a web page's host without www, and nothing for the browser's own pages", () => {
    expect(tabSite("https://www.lumen-linux.example/download")).toBe("lumen-linux.example");
    expect(tabSite("http://files.example.org/x")).toBe("files.example.org");
    for (const url of ["about:addons", "chrome://extensions", "file:///home/me/a.iso", "moz-extension://x/popup.html", undefined]) {
      expect(tabSite(url)).toBe("");
    }
  });

  it("shows and edits the rule that really decides, which may be a parent site's", () => {
    const r = rules({ sites: [{ site: "example.org", mode: "always" }, { site: "bank.example", mode: "never" }] });
    expect(siteChoice(r, "files.example.org")).toEqual({ site: "example.org", mode: "always" });
    expect(siteChoice(r, "lumen-linux.example")).toEqual({ site: "lumen-linux.example", mode: "ask" });
    expect(sitesWith(r, "example.org", "never")).toEqual([
      { site: "bank.example", mode: "never" }, { site: "example.org", mode: "never" },
    ]);
    expect(sitesWith(r, "example.org", "ask")).toEqual([{ site: "bank.example", mode: "never" }]);
    expect(sitesWith(r, "new.example", "always")).toHaveLength(3);
  });

  it("replaces a site found in both lists, so only the choice is left", () => {
    const r = rules({ sites: [{ site: "x.example", mode: "always" }, { site: "x.example", mode: "never" }] });
    expect(sitesWith(r, "x.example", "always")).toEqual([{ site: "x.example", mode: "always" }]);
  });

  it("says what the choice does, also when the default is to take", () => {
    expect(siteLine("ask", "ask")).toMatch(/asks/);
    expect(siteLine("ask", "take")).toMatch(/No rule/);
    expect(siteLine("never", "ask")).toMatch(/stay in the browser/);
  });
});

describe("the Catch downloads switch", () => {
  it("turns off to leave, and back on to what it was", () => {
    expect(whenForCatching(false, "take")).toBe("leave");
    expect(whenForCatching(true, "take")).toBe("take");
    expect(whenForCatching(true, null)).toBe("ask");
  });

  it("says honestly what happens, Always sites included", () => {
    expect(catchLine(rules({ when: "ask" }))).toBe("Moltrex asks about each download over 1\u00a0MB.");
    expect(catchLine(rules({ when: "take", min_size: 512 * 1024 }))).toBe("Downloads over 0.5\u00a0MB go straight to Moltrex.");
    expect(catchLine(rules({ when: "take", min_size: 0 }))).toBe("Downloads go straight to Moltrex.");
    expect(catchLine(rules({ when: "leave" }))).toMatch(/^Off: everything stays/);
    // A site's rule comes before `when` (D65): an Always site still goes to Moltrex.
    expect(catchLine(rules({ when: "leave", sites: [{ site: "a.example", mode: "always" }] })))
      .toMatch(/except from sites set to Always/);
  });
});

describe("what Moltrex is downloading", () => {
  it("checks the status reply and drops what isn't well formed", () => {
    const status = asStatus({
      v: 1, type: "status", speed: 25_690_000, downloads: [
        { id: "a", name: "Lumen.iso", state: "downloading", done: 1_008_000_000, total: 2_400_000_000, speed: 19_300_000, eta: 72 },
        { id: "b", name: "Qwen.gguf", state: "waiting", done: 0, total: null, speed: 0, eta: null },
        { id: "c", name: 7, state: "done" },
        "nonsense",
      ],
    });
    expect(status?.downloads.map((d) => d.id)).toEqual(["a", "b"]);
    expect(asStatus({ speed: -1, downloads: [] })).toBeNull();
    expect(asStatus(null)).toBeNull();
  });

  it("reads each state the way the window does, and an unknown one as plain text", () => {
    const base = { id: "a", name: "a.iso", done: 1_008_000_000, total: 2_400_000_000, speed: 19_300_000, eta: 72 };
    expect(downloadLine({ ...base, state: "downloading" })).toEqual({
      id: "a", name: "a.iso", percent: 42, detail: "18.4 MB/s · about 1 min left", tone: "active",
    });
    expect(downloadLine({ ...base, state: "downloading", speed: 0, eta: null }).detail).toBe("Starting");
    expect(downloadLine({ ...base, state: "waiting" }).detail).toBe("Up next");
    expect(downloadLine({ ...base, state: "paused" }).tone).toBe("quiet");
    expect(downloadLine({ ...base, state: "failed" }).tone).toBe("error");
    expect(downloadLine({ ...base, state: "done" })).toMatchObject({ percent: 100, tone: "done" });
    expect(downloadLine({ ...base, state: "verifying" })).toMatchObject({ detail: "verifying", tone: "quiet" });
    expect(downloadLine({ ...base, state: "downloading", total: null }).percent).toBe(0);
  });

  it("lists three rows, so the popup's buttons stay in view, and counts the rest", () => {
    const d = (id: string) => ({ id, name: `${id}.iso`, state: "waiting", done: 0, total: null, speed: 0, eta: null });
    expect(popupRows([d("a"), d("b")])).toMatchObject({ more: 0 });
    const noticed = popupRows(["a", "b", "c", "d"].map(d), { notice: true }); // D71: room for it
    expect([noticed.lines.length, noticed.more]).toEqual([2, 2]);
    const many = popupRows(["a", "b", "c", "d", "e"].map(d));
    expect(many.lines.map((l) => l.id)).toEqual(["a", "b", "c"]);
    expect(many.more).toBe(2);
  });

  it("writes numbers as moltrex/ui/format.py does", () => {
    expect(size(0)).toBe("0 B");
    expect(size(412 * MIB)).toBe("412 MB");
    expect(size(2_400_000_000)).toBe("2.24 GB");
    expect(size(1010 * MIB)).toBe("0.99 GB");
    expect(speed(0.5)).toBe("");
    expect(eta(0.2)).toBe("1 s");
    expect(eta(240)).toBe("4 min");
    expect(eta(3900)).toBe("1 h 5 min");
    expect(eta(7200)).toBe("2 h");
    expect(eta(90_000)).toBe("over a day");
  });
});

describe("what the options page accepts", () => {
  it("takes sizes in MB and stores whole KiB, as the app does", () => {
    expect(megabytes(MIB)).toBe("1");
    expect(megabytes(512 * 1024)).toBe("0.5");
    expect(bytesFromMegabytes("1")).toBe(MIB);
    expect(bytesFromMegabytes(" 0,5 ")).toBe(512 * 1024);
    expect(bytesFromMegabytes("0")).toBe(0);
    for (const bad of ["", "-1", "1e3", "one", "999999999"]) expect(bytesFromMegabytes(bad)).toBeNull();
  });

  it("cleans a typed site or file type, or refuses it", () => {
    expect(cleanSite(" WWW.Files.Example.org ")).toBe("files.example.org");
    expect(cleanSite("https://www.example.org/path?q=1")).toBe("example.org");
    expect(cleanSite("xn--bcher-kva.example")).toBe("xn--bcher-kva.example");
    for (const bad of ["", "exa mple.org", "-bad.example", "a..b", "javascript:alert(1)"]) expect(cleanSite(bad)).toBe("");
    expect(cleanType(".DOCX")).toBe("docx");
    expect(cleanType("tar-gz")).toBe("tar-gz"); // the app's own pattern allows - + _
    for (const bad of ["", "-x", "a b", "x".repeat(33)]) expect(cleanType(bad)).toBe("");
  });
});

// --- the background's side ---------------------------------------------------------------------

const WELCOME: Welcome = { protocol: 1, app_version: "0.4.0", features: ["rules", "status"], rules: null };

/** Moltrex behind the bridge: running or not, installed or not, and what it answers. */
class FakeMoltrex {
  running = true;
  installed = true;
  started = false;
  cached: Rules = rules({ rev: 4 });
  app: Rules = rules({ rev: 4 });
  remembered: When | null = null;
  sent: { type: string; fields: Record<string, unknown>; start: boolean }[] = [];
  refuse: { field: string; message: string } | null = null;

  private reach(start: boolean): void {
    if (!this.installed) throw new BridgeError("unreachable", "Specified native messaging host not found.");
    if (!this.running && start) {
      this.running = true;
      this.started = true;
    }
    if (!this.running) throw new BridgeError("not_running", "Moltrex isn't running.");
  }

  service(): PageService {
    return new PageService({
      bridge: {
        get welcome() {
          return WELCOME;
        },
        open: async ({ start = false }) => {
          this.reach(start);
          return WELCOME;
        },
        request: async (type, fields = {}, { start = false } = {}) => {
          this.reach(start);
          this.sent.push({ type, fields, start });
          const reply = (extra: Record<string, unknown>): Envelope => ({ v: 1, re: 1, type, ...extra });
          if (type === "get_status") return reply({ type: "status", speed: 0, downloads: [] });
          if (type === "set_rules") {
            if (this.refuse) {
              throw new BridgeError("invalid", this.refuse.message, { v: 1, type: "error", re: 1, field: this.refuse.field });
            }
            this.app = { ...this.app, ...(fields.changes as Partial<Rules>), rev: this.app.rev + 1 };
            return reply({ type: "rules", rules: this.app });
          }
          return reply({ type: "shown" });
        },
      },
      rules: { get: async () => this.cached, set: async (r) => void (this.cached = r) },
      remembered: { get: async () => this.remembered, set: async (w) => void (this.remembered = w) },
    });
  }
}

describe("the background answering the pages", () => {
  it("looks without ever starting Moltrex", async () => {
    const moltrex = new FakeMoltrex();
    moltrex.running = false;
    const reply = await moltrex.service().handle({ moltrex: "look", status: true });
    expect(reply).toMatchObject({ connection: "stopped", appVersion: null, status: null });
    expect(reply.rules).toEqual(moltrex.cached); // the catcher's copy, still shown
    expect(moltrex.started).toBe(false);
  });

  it("says when Moltrex isn't installed", async () => {
    const moltrex = new FakeMoltrex();
    moltrex.installed = false;
    expect((await moltrex.service().handle({ moltrex: "look" })).connection).toBe("missing");
  });

  it("gives the status and version when connected", async () => {
    const reply = await new FakeMoltrex().service().handle({ moltrex: "look", status: true });
    expect(reply).toMatchObject({ connection: "connected", appVersion: "0.4.0", status: { speed: 0, downloads: [] } });
  });

  it("changes rules through the app and keeps its answer as the catcher's copy", async () => {
    const moltrex = new FakeMoltrex();
    const reply = await moltrex.service().handle({ moltrex: "change", changes: { when: "take" } });
    expect(moltrex.sent).toEqual([{ type: "set_rules", fields: { changes: { when: "take" } }, start: false }]);
    expect(reply.rules).toMatchObject({ when: "take", rev: 5 });
    expect(moltrex.cached.rev).toBe(5);
  });

  it("passes on the app's refusal with the rule it names, and saves nothing", async () => {
    const moltrex = new FakeMoltrex();
    moltrex.refuse = { field: "sites", message: "bad site isn't a website's name, like example.org." };
    const reply = await moltrex.service().handle({ moltrex: "change", changes: { sites: [{ site: "bad site", mode: "always" }] } });
    expect(reply).toMatchObject({ connection: "connected", problem: { field: "sites" } });
    expect(moltrex.cached.rev).toBe(4);
  });

  it("turns catching off and back on to the mode it had", async () => {
    const moltrex = new FakeMoltrex();
    moltrex.cached = moltrex.app = rules({ when: "take" });
    const service = moltrex.service();
    expect((await service.handle({ moltrex: "catching", on: false })).rules.when).toBe("leave");
    expect(moltrex.remembered).toBe("take");
    expect((await service.handle({ moltrex: "catching", on: true })).rules.when).toBe("take");
  });

  it("starts Moltrex only when asked to: Start, or Open Moltrex", async () => {
    const moltrex = new FakeMoltrex();
    moltrex.running = false;
    expect((await moltrex.service().handle({ moltrex: "start" })).connection).toBe("connected");
    expect(moltrex.started).toBe(true);
    moltrex.running = false;
    await moltrex.service().handle({ moltrex: "show" });
    expect(moltrex.sent.at(-1)).toEqual({ type: "show", fields: {}, start: true });
  });
});

describe("who may ask, and what", () => {
  it("answers only the extension's own pages, not a content script in a web page", () => {
    const own = "moz-extension://abc/";
    expect(fromOwnPage({ id: "me", url: "moz-extension://abc/popup.html" }, "me", own)).toBe(true);
    expect(fromOwnPage({ id: "me", url: "https://evil.example/" }, "me", own)).toBe(false);
    expect(fromOwnPage({ id: "other", url: "moz-extension://abc/popup.html" }, "me", own)).toBe(false);
    expect(fromOwnPage({ id: "me" }, "me", own)).toBe(false);
  });

  it("takes only known requests and passes only the protocol's rule names on", () => {
    expect(asPageRequest({ moltrex: "look", status: true })).toEqual({ moltrex: "look", status: true });
    expect(asPageRequest({ moltrex: "change", changes: { when: "take", evil: 1 } }))
      .toEqual({ moltrex: "change", changes: { when: "take" } });
    expect(asPageRequest({ moltrex: "change", changes: { evil: 1 } })).toBeNull();
    expect(asPageRequest({ moltrex: "catching", on: "yes" })).toBeNull();
    expect(asPageRequest({ moltrex: "delete_everything" })).toBeNull();
    expect(asPageRequest("look")).toBeNull();
  });
});
