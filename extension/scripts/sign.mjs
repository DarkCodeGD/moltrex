// SPDX-License-Identifier: GPL-3.0-or-later
// Sign the Firefox build as an unlisted add-on on AMO, so the owner's everyday Firefox keeps
// Moltrex installed across restarts while we dogfood (docs/DOGFOOD.md). Unlisted means signed
// but not published: AMO checks it automatically and hands back an .xpi, and nobody else sees it.
//
//   WEB_EXT_API_KEY=user:... WEB_EXT_API_SECRET=... npm run sign:firefox
//
// The keys are your own, from https://addons.mozilla.org/developers/addon/api/key/. web-ext reads
// them from the environment, so they never appear on a command line (or in `ps`).
//
// What it does:
//   1. refuses if extension/ or the icons have uncommitted changes, because the version and the
//      source archive both come from the commit;
//   2. builds the release Firefox build (no dev probe) as version x.y.z.<commit count>, since
//      AMO signs each version only once;
//   3. archives the source of that commit (extension/ and data/icons, tracked files only) for
//      AMO, because the background script is bundled by esbuild;
//   4. runs `web-ext sign --channel unlisted`; the signed .xpi lands in web-ext-artifacts/.
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { ROOT, build, withBuildNumber } from "./build.mjs";

const REPO = resolve(ROOT, "..");
const ARTIFACTS = join(ROOT, "web-ext-artifacts");
const SOURCES = ["extension", "data/icons"]; // everything the Firefox build is made from

const git = (...args) => execFileSync("git", args, { cwd: REPO, encoding: "utf8" }).trimEnd();

function fail(...lines) {
  for (const line of lines) console.error(line);
  process.exit(1);
}

if (!process.env.WEB_EXT_API_KEY || !process.env.WEB_EXT_API_SECRET) {
  fail(
    "Set WEB_EXT_API_KEY and WEB_EXT_API_SECRET first: your AMO API key (\"JWT issuer\") and",
    "secret, from https://addons.mozilla.org/developers/addon/api/key/ (free, needs a Firefox account).",
  );
}
const dirty = git("status", "--porcelain", "--", ...SOURCES);
if (dirty) fail("Commit these first, so the signed build matches a commit:", dirty);

const version = withBuildNumber(
  JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8")).version,
  Number(git("rev-list", "--count", "HEAD")),
);
await build("firefox", { version });
console.log(`built dist/firefox ${version} (release)`);

mkdirSync(ARTIFACTS, { recursive: true });
const source = join(ARTIFACTS, `moltrex-source-${version}.zip`);
git("archive", "--format=zip", "-o", source, "HEAD", ...SOURCES);
console.log(`source for AMO: ${source}`);

const webExt = spawn(
  join(ROOT, "node_modules/.bin/web-ext"),
  [
    "sign",
    "--channel", "unlisted",
    "--source-dir", join(ROOT, "dist", "firefox"),
    "--artifacts-dir", ARTIFACTS,
    "--upload-source-code", source,
  ],
  { stdio: "inherit" },
);
webExt.on("exit", (code) => {
  if (code === 0) {
    console.log(`\nSigned. Open the .xpi in ${ARTIFACTS} with Firefox (or drag it onto about:addons).`);
  }
  process.exit(code ?? 1);
});
