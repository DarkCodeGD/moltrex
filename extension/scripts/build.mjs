// SPDX-License-Identifier: GPL-3.0-or-later
// Builds the extension for each browser family from one source (D61):
//
//   node scripts/build.mjs                 both targets, into dist/firefox and dist/chromium
//   node scripts/build.mjs firefox --dev   one target, with the dev probe (see src/background.ts)
//
// The two builds share every line of code and differ only in their manifest: Firefox runs the
// background as an event page and is identified by its Gecko id; Chromium runs it as a service
// worker and is identified by the public key pinned in chromium-dev-key.txt (D18, D60).
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const TARGETS = ["firefox", "chromium"];
const ICON_SIZES = [16, 32, 48, 128];
const MIN_FIREFOX = "140.0"; // the current ESR: MV3 event pages, promise-based chrome.* APIs
const MIN_CHROMIUM = "121"; // keeps a service worker alive while a native port is open

const readJson = (path) => JSON.parse(readFileSync(join(ROOT, path), "utf8"));

/** The version a signed dogfood build carries: package.json's, plus a fourth part that grows
 * with every commit (`git rev-list --count HEAD`), because AMO signs each version only once.
 * A later 1.0.0 still counts as newer than any 0.1.0.N. */
export function withBuildNumber(version, buildNumber) {
  if (!/^\d+\.\d+\.\d+$/.test(version)) throw new Error(`expected x.y.z, got ${version}`);
  if (!Number.isSafeInteger(buildNumber) || buildNumber < 0) throw new Error(`bad build number ${buildNumber}`);
  return `${version}.${buildNumber}`;
}

/** The manifest one target ships, built from the shared manifest.json. `version` overrides
 * package.json's (a signed dogfood build, see withBuildNumber). */
export function manifestFor(target, { version } = {}) {
  const base = readJson("manifest.json");
  const identity = readJson("identity.json");
  const manifest = { ...base, version: version ?? readJson("package.json").version };
  if (target === "firefox") {
    manifest.background = { scripts: ["background.js"] };
    manifest.browser_specific_settings = {
      gecko: {
        id: identity.gecko_id,
        strict_min_version: MIN_FIREFOX,
        // Firefox's data consent: nothing leaves this computer. Downloads go to the user's own
        // Moltrex through native messaging, never to us or anyone else (D61).
        data_collection_permissions: { required: ["none"] },
      },
      // Android has no native messaging, so Moltrex can't work there. This only gives the
      // linter a version that knows the consent key above (Firefox for Android 142).
      gecko_android: { strict_min_version: "142.0" },
    };
  } else if (target === "chromium") {
    manifest.background = { service_worker: "background.js" };
    manifest.key = readFileSync(join(ROOT, identity.chromium_key_file), "utf8").trim();
    manifest.minimum_chrome_version = MIN_CHROMIUM;
  } else {
    throw new Error(`unknown target ${target}: one of ${TARGETS.join(", ")}`);
  }
  return manifest;
}

function esbuildOptions(target, out, dev) {
  return {
    entryPoints: {
      background: join(ROOT, "src/background.ts"),
      popup: join(ROOT, "src/popup.ts"), // the toolbar popup (static/popup.html)
      options: join(ROOT, "src/options.ts"), // the options page (static/options.html)
      content: join(ROOT, "src/content.ts"), // the bypass key, on every page (D70)
    },
    outdir: out,
    bundle: true,
    format: "iife", // a classic script, which both an event page and a service worker run
    target: target === "firefox" ? `firefox${parseInt(MIN_FIREFOX, 10)}` : `chrome${MIN_CHROMIUM}`,
    sourcemap: dev ? "inline" : false,
    define: { __DEV__: String(dev) },
    legalComments: "none",
    logLevel: "warning",
  };
}

function writeStatic(target, out, version) {
  const manifest = manifestFor(target, { version });
  writeFileSync(join(out, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
  cpSync(join(ROOT, "static"), out, { recursive: true }); // the pages' HTML and CSS
  mkdirSync(join(out, "icons"), { recursive: true });
  for (const size of ICON_SIZES) {
    const icon = join(ROOT, `../data/icons/hicolor/${size}x${size}/apps/moltrex.png`);
    cpSync(icon, join(out, `icons/${size}.png`));
  }
}

/** Build one target into `out` (default dist/<target>). With `watch`, keep rebuilding on change
 * and return the esbuild context so the caller can stop it. `version` overrides package.json's. */
export async function build(target, { out = join(ROOT, "dist", target), dev = false, watch = false, version } = {}) {
  manifestFor(target); // fail on an unknown target before touching the folder
  rmSync(out, { recursive: true, force: true });
  mkdirSync(out, { recursive: true });
  writeStatic(target, out, version);
  const options = esbuildOptions(target, out, dev);
  if (!watch) {
    await esbuild.build(options);
    return null;
  }
  const context = await esbuild.context(options);
  await context.watch();
  return context;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const dev = args.includes("--dev");
  const chosen = args.filter((a) => !a.startsWith("--"));
  for (const target of chosen.length ? chosen : TARGETS) {
    await build(target, { dev });
    console.log(`built dist/${target}${dev ? " (dev)" : ""}`);
  }
}
