// SPDX-License-Identifier: GPL-3.0-or-later
// The bypass key (D58, D70): which clicks count, who may arm it, and that it's one download,
// soon after the click.

import { describe, expect, it } from "vitest";
import { BYPASS_MS, Bypass, type BypassKey, type Modifiers, fromContentScript, held, isBypassMessage, onLink } from "../src/bypass";

const NONE: Modifiers = { altKey: false, ctrlKey: false, shiftKey: false, metaKey: false };
const ALT = { ...NONE, altKey: true };
const SHIFT = { ...NONE, shiftKey: true };
const CTRL_ALT = { ...NONE, ctrlKey: true, altKey: true };
const ALT_SHIFT = { ...NONE, altKey: true, shiftKey: true };
const META_ALT = { ...NONE, metaKey: true, altKey: true };

describe("which clicks count", () => {
  it.each<[BypassKey, Modifiers, boolean]>([
    ["alt", ALT, true],
    ["alt", NONE, false],
    ["alt", CTRL_ALT, false], // a different combination, as it is on the keyboard
    ["alt", ALT_SHIFT, false],
    ["alt", META_ALT, false],
    ["shift", SHIFT, true],
    ["shift", ALT_SHIFT, false],
    ["ctrl+alt", CTRL_ALT, true],
    ["ctrl+alt", ALT, false],
    ["none", ALT, false],
    ["none", NONE, false],
  ])("%s with %o: %s", (key, modifiers, counts) => {
    expect(held(key, modifiers)).toBe(counts);
  });
});

describe("clicks on a link", () => {
  it("also on something inside it, but not on an <a> that leads nowhere", () => {
    const link = { localName: "a", href: "https://x.example/f.iso" };
    expect(onLink([{ localName: "b" }, link, { localName: "body" }, {}])).toBe(true);
    expect(onLink([{ localName: "area", href: "https://x.example/map" }])).toBe(true);
    expect(onLink([{ localName: "a", href: "" }])).toBe(false);
    expect(onLink([{ localName: "button" }, { localName: "link", href: "x.css" }])).toBe(false);
  });
});

describe("who may arm it", () => {
  it("only this extension's content script, from inside a tab", () => {
    expect(fromContentScript({ id: "own", tab: { id: 3 } }, "own")).toBe(true);
    expect(fromContentScript({ id: "own" }, "own")).toBe(false); // one of its own pages
    expect(fromContentScript({ id: "other", tab: { id: 3 } }, "own")).toBe(false);
  });

  it("knows its message and nothing else", () => {
    expect(isBypassMessage({ moltrex: "bypass" })).toBe(true);
    for (const other of [null, "bypass", { moltrex: "look" }, { kind: "bypass" }, []]) {
      expect(isBypassMessage(other)).toBe(false);
    }
  });
});

class Clock {
  t = 1_000_000;
  stored = 0;
  bypass(): Bypass {
    return new Bypass(
      { get: async () => this.stored, set: async (until) => void (this.stored = until) },
      () => this.t,
    );
  }
}

describe("the one-shot", () => {
  it("lets one download through, then catching goes on", async () => {
    const clock = new Clock();
    const bypass = clock.bypass();
    expect(await bypass.take()).toBe(false); // never armed
    await bypass.arm();
    clock.t += 3_000; // the download starts a few seconds after the click
    expect(await bypass.take()).toBe(true);
    expect(await bypass.take()).toBe(false);
  });

  it("runs out when no download follows the click", async () => {
    const clock = new Clock();
    const bypass = clock.bypass();
    await bypass.arm();
    clock.t += BYPASS_MS + 1;
    expect(await bypass.take()).toBe(false);
  });

  it("survives the background starting afresh (a Chromium service worker)", async () => {
    const clock = new Clock();
    await clock.bypass().arm();
    const woken = clock.bypass(); // a new script, the same session storage
    expect(await woken.take()).toBe(true);
    expect(await clock.bypass().take()).toBe(false); // used up for every copy
  });
});
