// SPDX-License-Identifier: GPL-3.0-or-later
// Saying why the browser kept a download (D71): the words for each reason, once per reason per
// browser session, and the popup taking it away.

import { describe, expect, it } from "vitest";
import { type Notice, Notices, type Why, noticeFor } from "../src/notice";

describe("the words", () => {
  it.each<[Why, string, RegExp]>([
    [{ kind: "bridge", code: "unreachable", message: "Specified native messaging host not found." }, "missing", /can’t find the Moltrex app/],
    [{ kind: "bridge", code: "unreachable", message: "No such native application io.github.darkcodegd.moltrex" }, "missing", /can’t find/],
    [{ kind: "bridge", code: "not_running", message: "Moltrex isn't running." }, "stopped", /Moltrex didn’t start/],
    [{ kind: "bridge", code: "version", message: "too old" }, "version", /Update the older one/],
    [{ kind: "failed" }, "failed", /Its log says what/],
    [{ kind: "refused", message: null }, "refused", /couldn’t take the link/],
    [{ kind: "private" }, "private", /private window/],
    [{ kind: "old_app" }, "old_app", /too old for “Download link with Moltrex”/],
  ])("%o", (why, key, words) => {
    const notice = noticeFor(why);
    expect(notice.key).toBe(key);
    expect(notice.text).toMatch(/^The browser downloaded a file itself: /);
    expect(notice.text).toMatch(words);
  });

  it("quotes Moltrex's own reason when it gave one", () => {
    expect(noticeFor({ kind: "refused", message: "Moltrex can't download ftp links." }).text)
      .toContain("Moltrex said “Moltrex can't download ftp links.”");
  });
});

class Browser {
  state: { notice: Notice | null; told: string[] } = { notice: null, told: [] };
  badges: (string | null)[] = [];
  notices(): Notices {
    return new Notices({
      store: { get: async () => this.state, set: async (s) => void (this.state = s) },
      badge: async (n) => void this.badges.push(n?.text ?? null),
    });
  }
}

const GONE: Why = { kind: "bridge", code: "unreachable", message: "Specified native messaging host not found." };

describe("once", () => {
  it("says a reason the first time only, in the whole browser session", async () => {
    const browser = new Browser();
    expect(await browser.notices().tell(GONE)).toBe(true);
    expect(await browser.notices().tell(GONE)).toBe(false); // another download, same cause
    expect(browser.badges).toHaveLength(1);
    await browser.notices().take(); // seen
    expect(await browser.notices().tell(GONE)).toBe(false); // still not again
  });

  it("says a different reason even while the first is waiting", async () => {
    const browser = new Browser();
    await browser.notices().tell(GONE);
    expect(await browser.notices().tell({ kind: "private" })).toBe(true);
    expect((await browser.notices().take())?.key).toBe("private"); // the newest
  });

  it("is taken by the popup, which clears the toolbar's mark", async () => {
    const browser = new Browser();
    expect(await browser.notices().take()).toBeNull();
    await browser.notices().tell({ kind: "failed" });
    const notice = await browser.notices().take();
    expect(notice?.key).toBe("failed");
    expect(browser.badges.at(-1)).toBeNull();
    expect(await browser.notices().take()).toBeNull(); // shown once
  });
});
