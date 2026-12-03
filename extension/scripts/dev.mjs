// SPDX-License-Identifier: GPL-3.0-or-later
// The dev loop, with no browser accounts and no store (D61):
//
//   npm run dev:firefox   Firefox, a throwaway profile, the extension loaded as a temporary add-on
//   npm run dev:chrome    the first Chromium browser found (or $MOLTREX_CHROMIUM), a dev profile
//                         kept in .dev-profiles/<browser>, the extension loaded unpacked
//
// esbuild rebuilds on every save and web-ext reloads the extension. Extra arguments go to
// `web-ext run`, e.g. `npm run dev:firefox -- --arg=--headless`. The dev build's background says
// hello to Moltrex once at startup and logs whether it got through ("Moltrex dev: ...").
//
// The extension reaches Moltrex only through the native-messaging manifest Moltrex writes for
// each browser that has run on this account (D60): start Moltrex once after a browser's first
// run. This script warns when the manifest isn't there. Google Chrome reads that manifest from
// its profile folder, not from ~/.config (D62), so the dev profile gets a copy on every run;
// keeping the profile also keeps any site logins a test needs.
import { spawn } from "node:child_process";
import { accessSync, constants, copyFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, delimiter, join } from "node:path";
import { ROOT, build } from "./build.mjs";

// Each Chromium browser and the folder where it reads native-messaging manifests (D18).
const CHROMIUM = [
  ["google-chrome", "google-chrome"],
  ["chromium", "chromium"],
  ["chromium-browser", "chromium"],
  ["brave-browser", "BraveSoftware/Brave-Browser"],
  ["microsoft-edge", "microsoft-edge"],
  ["vivaldi", "vivaldi"],
];

function which(command) {
  for (const folder of (process.env.PATH ?? "").split(delimiter)) {
    const path = join(folder, command);
    try {
      accessSync(path, constants.X_OK);
      return path;
    } catch {
      // not here
    }
  }
  return null;
}

function chromiumBinary() {
  const chosen = process.env.MOLTREX_CHROMIUM;
  if (chosen) return { binary: which(chosen) ?? chosen, folder: CHROMIUM.find(([c]) => chosen.endsWith(c))?.[1] };
  for (const [command, folder] of CHROMIUM) {
    const binary = which(command);
    if (binary) return { binary, folder };
  }
  return null;
}

const { host } = JSON.parse(readFileSync(join(ROOT, "identity.json"), "utf8"));

/** The manifest Moltrex registered for this browser (`folder` null: Firefox), or null with a
 * warning when there isn't one yet. */
function registered(folder) {
  const config = process.env.XDG_CONFIG_HOME || join(homedir(), ".config");
  const path = folder === null
    ? join(homedir(), ".mozilla/native-messaging-hosts", `${host}.json`)
    : join(config, folder, "NativeMessagingHosts", `${host}.json`);
  if (existsSync(path)) return path;
  console.warn(`⚠ ${path} doesn't exist yet, so this browser can't reach Moltrex.`);
  console.warn("  Start Moltrex once (it registers itself with every browser that has run here).");
  return null;
}

/** A dev profile kept between runs, holding a copy of the registered manifest. */
function devProfile(binary, folder) {
  const profile = join(ROOT, ".dev-profiles", basename(binary));
  mkdirSync(join(profile, "NativeMessagingHosts"), { recursive: true });
  const manifest = folder ? registered(folder) : null;
  if (manifest) copyFileSync(manifest, join(profile, "NativeMessagingHosts", `${host}.json`));
  else if (!folder) console.warn(`⚠ Don't know where ${binary} keeps its settings: copy Moltrex's manifest into ${profile}/NativeMessagingHosts.`);
  return profile;
}

const target = process.argv[2];
const extra = process.argv.slice(3);
const args = ["run", "--source-dir", join(ROOT, "dist", target)];
if (target === "firefox") {
  registered(null);
  args.push("--target", "firefox-desktop");
} else if (target === "chromium") {
  const found = chromiumBinary();
  if (found === null) {
    console.error("No Chromium browser found. Set MOLTREX_CHROMIUM to one, e.g. MOLTREX_CHROMIUM=brave-browser.");
    process.exit(1);
  }
  const profile = devProfile(found.binary, found.folder);
  args.push("--target", "chromium", "--chromium-binary", found.binary);
  args.push("--chromium-profile", profile, "--keep-profile-changes");
} else {
  console.error("usage: node scripts/dev.mjs firefox|chromium [web-ext run options]");
  process.exit(2);
}

const watcher = await build(target, { dev: true, watch: true });
const webExt = spawn(join(ROOT, "node_modules/.bin/web-ext"), [...args, ...extra], { stdio: "inherit" });
const stop = async (code) => {
  await watcher?.dispose();
  process.exit(code ?? 0);
};
webExt.on("exit", stop);
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => webExt.kill(signal));
