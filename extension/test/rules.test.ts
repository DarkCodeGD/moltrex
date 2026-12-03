// SPDX-License-Identifier: GPL-3.0-or-later
// The rules' verdict (PROTOCOL.md "How the rules decide", D65). The cases are shared with the
// app's tests (docs/protocol-rules-cases.json): the extension and Moltrex must never disagree.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { DEFAULT_RULES, type Judged, type Rules, asRules, fileType, judge } from "../src/rules";

interface Case {
  name: string;
  rules?: Partial<Rules>;
  download: Judged;
  expect: string;
  site?: string;
}

const shared = JSON.parse(
  readFileSync(join(import.meta.dirname, "../../docs/protocol-rules-cases.json"), "utf8"),
) as { defaults: Rules; cases: Case[] };

describe("the shared rule cases", () => {
  it("start from the same defaults the extension assumes before it hears from Moltrex", () => {
    expect({ ...shared.defaults, rev: 0 }).toEqual(DEFAULT_RULES);
  });

  it.each(shared.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const verdict = judge({ ...shared.defaults, ...c.rules }, c.download);
    expect(verdict.action).toBe(c.expect);
    if (c.site !== undefined) expect(verdict.site).toBe(c.site);
  });
});

describe("file types", () => {
  it.each([
    ["Thesis.PDF", "https://x.example/get", "pdf"],
    [null, "https://x.example/a%20b.tar.GZ?x=1", "gz"],
    [null, "https://x.example/", ""],
    [".bashrc", "https://x.example/x", ""],
    ["archive.", "https://x.example/x", ""],
    [null, "not a url", ""],
  ] as const)("%s from %s is %j", (filename, url, kind) => {
    expect(fileType(filename, url)).toBe(kind);
  });
});

describe("rules from the app are checked, not trusted", () => {
  const good = { ...shared.defaults, rev: 4, sites: [{ site: "A.Example", mode: "always" }], extra: 1 };

  it("loads well-formed rules, lower-casing what's compared and ignoring unknown fields", () => {
    expect(asRules(good)).toEqual({ ...shared.defaults, rev: 4, sites: [{ site: "a.example", mode: "always" }] });
  });

  it.each([
    ["not an object", 7],
    ["a negative rev", { ...good, rev: -1 }],
    ["an unknown when", { ...good, when: "sometimes" }],
    ["a fractional size", { ...good, min_size: 1.5 }],
    ["a site without a mode", { ...good, sites: [{ site: "a.example" }] }],
    ["skip types that aren't text", { ...good, skip_types: [1] }],
    ["an unknown bypass key", { ...good, bypass_key: "meta" }],
    ["a missing switch", { ...good, private_windows: undefined }],
  ])("refuses %s", (_why, value) => {
    expect(asRules(value)).toBeNull();
  });
});
