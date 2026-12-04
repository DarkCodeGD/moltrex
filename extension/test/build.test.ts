// SPDX-License-Identifier: GPL-3.0-or-later
// The two builds (D61): same code, a manifest each, and ids that keep matching the
// native-messaging manifests Moltrex writes (D18, D60).

import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, describe, expect, it } from "vitest";
// @ts-expect-error: a plain .mjs build script, without type declarations
import { build, ROOT, withBuildNumber } from "../scripts/build.mjs";

const out = mkdtempSync(join(tmpdir(), "moltrex-ext-"));
afterAll(() => rmSync(out, { recursive: true, force: true }));

const identity = JSON.parse(readFileSync(join(ROOT, "identity.json"), "utf8"));
const read = (path: string) => readFileSync(join(out, path), "utf8");
const manifest = (target: string) => JSON.parse(read(`${target}/manifest.json`));

/** Chromium's id for an unpacked extension: SHA-256 of its public key, first 32 hex digits as a-p. */
function chromiumId(keyBase64: string): string {
  const hex = createHash("sha256").update(Buffer.from(keyBase64, "base64")).digest("hex").slice(0, 32);
  return [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join("");
}

describe.each(["firefox", "chromium"])("the %s build", (target) => {
  it("builds a bundle, the manifest and the icons", async () => {
    await build(target, { out: join(out, target) });
    const m = manifest(target);
    expect(m.manifest_version).toBe(3);
    expect(m.version).toBe(JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8")).version);
    // Each permission is asked of the user at install: every one must earn its place.
    expect(m.permissions).toEqual([
      "nativeMessaging", // the line to Moltrex (D59)
      "downloads", // see a download start, pause, resume, cancel and erase it (D57)
      "cookies", // the download's own cookies, so a logged-in download works in Moltrex (D56)
      "storage", // the cached rules, and which downloads are paused (D58, D65)
      "contextMenus", // "Download link with Moltrex" on links; no install warning (D69)
    ]);
    expect(m.host_permissions).toEqual(["<all_urls>"]); // cookies.getAll needs the site's host
    for (const icon of Object.values<string>(m.icons)) expect(existsSync(join(out, target, icon))).toBe(true);
    const bundle = read(`${target}/background.js`);
    expect(bundle).toContain(identity.host);
    expect(bundle).not.toContain("Moltrex dev:"); // the dev probe is gone from release builds
    expect(bundle).not.toMatch(/^\s*(import|export)\b/m); // a classic script
  });

  it("puts the bypass key's content script on every page, small and with nothing else (D70)", () => {
    const m = manifest(target);
    expect(m.content_scripts).toEqual([
      { matches: ["<all_urls>"], js: ["content.js"], all_frames: true, run_at: "document_start" },
    ]);
    const script = read(`${target}/content.js`);
    expect(script.length).toBeLessThan(2048); // it runs in every frame of every page
    expect(script).not.toMatch(/connectNative|sendNativeMessage|cookies|downloads\./); // no bridge, no catcher
    expect(script).toContain("isTrusted");
  });

  it("ships the toolbar popup and the options page, each loading only its own files", () => {
    const m = manifest(target);
    expect(m.action).toMatchObject({ default_popup: "popup.html", default_title: "Moltrex" });
    expect(m.options_ui).toEqual({ page: "options.html", open_in_tab: true });
    for (const page of ["popup", "options"]) {
      const html = read(`${target}/${page}.html`);
      // MV3 pages run no inline script: each loads its bundle, and its styles, from the package.
      expect(html).toContain(`<script src="${page}.js" defer></script>`);
      expect(html).not.toMatch(/<script>(?!<\/script>)|\son[a-z]+=|https?:\/\/(?!www\.w3\.org)/i);
      for (const file of [`${page}.js`, `${page}.css`, "pages.css"]) expect(existsSync(join(out, target, file))).toBe(true);
      // Text from the app or a web page is set as text, never parsed as markup.
      expect(read(`${target}/${page}.js`)).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write/);
    }
  });
});

it("gives Firefox its event page and Gecko id, and nothing of Chromium's", () => {
  const m = manifest("firefox");
  expect(m.background).toEqual({ scripts: ["background.js"] });
  expect(m.browser_specific_settings.gecko.id).toBe(identity.gecko_id);
  expect(m).not.toHaveProperty("key");
});

it("gives Chromium its service worker and the key that pins its id", () => {
  const m = manifest("chromium");
  expect(m.background).toEqual({ service_worker: "background.js" });
  expect(chromiumId(m.key)).toBe("bphpahopimfacbhifdijipgaecfbohae");
  expect(m).not.toHaveProperty("browser_specific_settings");
});

it("keeps the dev probe in dev builds", async () => {
  await build("firefox", { out: join(out, "dev"), dev: true });
  expect(read("dev/background.js")).toContain("Moltrex dev:");
});

it("refuses an unknown target", async () => {
  await expect(build("safari", { out: join(out, "safari") })).rejects.toThrow(/unknown target/);
});

describe("a signed dogfood build", () => {
  it("carries package.json's version plus the commit count, which AMO needs new each time", async () => {
    expect(withBuildNumber("0.1.0", 412)).toBe("0.1.0.412");
    await build("firefox", { out: join(out, "signed"), version: "0.1.0.412" });
    expect(JSON.parse(read("signed/manifest.json")).version).toBe("0.1.0.412");
    expect(read("signed/background.js")).not.toContain("Moltrex dev:"); // a release build
  });

  it("refuses a version Firefox wouldn't take", () => {
    expect(() => withBuildNumber("0.1", 3)).toThrow();
    expect(() => withBuildNumber("0.1.0", -1)).toThrow();
    expect(() => withBuildNumber("0.1.0", Number.NaN)).toThrow();
  });
});
