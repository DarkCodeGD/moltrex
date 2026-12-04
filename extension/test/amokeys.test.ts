// SPDX-License-Identifier: GPL-3.0-or-later
// The remembered AMO keys for `npm run sign:firefox` (D66): kept outside the repository, readable
// only by their owner, and never trusted when the file is garbled.

import { mkdtempSync, rmSync, statSync, writeFileSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
// @ts-expect-error: a plain ES module script, like build.mjs
import { forgetKeys, keysPath, readKeys, saveKeys, validIssuer, validSecret } from "../scripts/amo-keys.mjs";

const KEYS = { issuer: "user:20383837:128", secret: "a1b2c3d4".repeat(8) };
const folders: string[] = [];

function scratch(): string {
  const folder = mkdtempSync(join(tmpdir(), "amo-keys-"));
  folders.push(folder);
  return folder;
}

afterEach(() => {
  for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true });
});

describe("the remembered keys", () => {
  it("live in the user's config folder, never the repository", () => {
    expect(keysPath({ XDG_CONFIG_HOME: "/home/me/.config" })).toBe("/home/me/.config/moltrex-dev/amo-keys.json");
    expect(keysPath({ XDG_CONFIG_HOME: "relative" })).toMatch(/\/\.config\/moltrex-dev\/amo-keys\.json$/);
  });

  it("are saved readable only by their owner, and read back", () => {
    const path = join(scratch(), "moltrex-dev", "amo-keys.json");
    saveKeys(KEYS, path);
    expect(statSync(path).mode & 0o777).toBe(0o600);
    expect(statSync(join(path, "..")).mode & 0o777).toBe(0o700);
    expect(readKeys(path)).toEqual(KEYS);
  });

  it("tighten a file someone copied with looser rights", () => {
    const path = join(scratch(), "amo-keys.json");
    writeFileSync(path, JSON.stringify(KEYS));
    chmodSync(path, 0o644);
    expect(readKeys(path)).toEqual(KEYS);
    expect(statSync(path).mode & 0o777).toBe(0o600);
  });

  it("are none when missing, garbled or forgotten", () => {
    const path = join(scratch(), "amo-keys.json");
    expect(readKeys(path)).toBeNull();
    writeFileSync(path, "{not json", { mode: 0o600 });
    expect(readKeys(path)).toBeNull();
    writeFileSync(path, JSON.stringify({ issuer: KEYS.secret, secret: KEYS.issuer }), { mode: 0o600 });
    expect(readKeys(path)).toBeNull(); // swapped
    saveKeys(KEYS, path);
    forgetKeys(path);
    expect(readKeys(path)).toBeNull();
  });
});

describe("telling the two keys apart, as pasted", () => {
  it.each([
    ["user:20383837:128", true, false],
    ["  user:1:2", false, false],
    [KEYS.secret, false, true],
    ["short", false, false],
    ["has spaces in it and is long enough to pass", false, false],
  ])("%s", (value, issuer, secret) => {
    expect(validIssuer(value)).toBe(issuer);
    expect(validSecret(value)).toBe(secret);
  });
});
