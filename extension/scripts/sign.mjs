// SPDX-License-Identifier: GPL-3.0-or-later
// Sign the Firefox build as an unlisted add-on on AMO, so the owner's everyday Firefox keeps
// Moltrex installed across restarts while we dogfood (docs/DOGFOOD.md). Unlisted means signed
// but not published: AMO checks it automatically and hands back an .xpi, and nobody else sees it.
//
//   npm run sign:firefox                 the first time, it asks for your keys and remembers them
//   npm run sign:firefox -- --new-keys   forget the remembered keys and ask again
//
// The keys are your own, from https://addons.mozilla.org/developers/addon/api/key/ (amo-keys.mjs
// says where they're kept). web-ext reads them from the environment, so they never appear on a
// command line (or in `ps`). WEB_EXT_API_KEY / WEB_EXT_API_SECRET, if set, win.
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
import { existsSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { askKeys, forgetKeys, readKeys } from "./amo-keys.mjs";
import { ROOT, build, withBuildNumber } from "./build.mjs";

const REPO = resolve(ROOT, "..");
const ARTIFACTS = join(ROOT, "web-ext-artifacts");
const SOURCES = ["extension", "data/icons"]; // everything the Firefox build is made from

const git = (...args) => execFileSync("git", args, { cwd: REPO, encoding: "utf8" }).trimEnd();

function fail(...lines) {
  for (const line of lines) console.error(line);
  process.exit(1);
}

const dirty = git("status", "--porcelain", "--", ...SOURCES);
if (dirty) fail("Commit these first, so the signed build matches a commit:", dirty);

// The keys: the environment's, else the remembered ones, else ask (and offer to remember).
if (process.argv.includes("--new-keys")) forgetKeys();
let keys = null;
let remembered = false;
if (process.env.WEB_EXT_API_KEY && process.env.WEB_EXT_API_SECRET) {
  keys = { issuer: process.env.WEB_EXT_API_KEY, secret: process.env.WEB_EXT_API_SECRET };
} else if ((keys = readKeys()) !== null) {
  remembered = true;
  console.log("Using your remembered Mozilla API keys.");
} else if (process.stdin.isTTY) {
  keys = await askKeys();
} else {
  fail(
    "No Mozilla API keys: run this in a terminal, and it asks for them,",
    "or set WEB_EXT_API_KEY and WEB_EXT_API_SECRET.",
  );
}

const version = withBuildNumber(
  JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8")).version,
  Number(git("rev-list", "--count", "HEAD")),
);
// Signed already, with the .xpi here: nothing to send (AMO would refuse the version anyway).
const signed = existsSync(ARTIFACTS) && readdirSync(ARTIFACTS).find((f) => f.endsWith(`-${version}.xpi`));
if (signed) {
  console.log(`Version ${version} is signed already: ${join(ARTIFACTS, signed)}`);
  console.log("Install that file in Firefox. A new version needs a new commit first.");
  process.exit(0);
}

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
  {
    stdio: ["inherit", "inherit", "pipe"], // its errors still show, and are read for the cases below
    env: { ...process.env, WEB_EXT_API_KEY: keys.issuer, WEB_EXT_API_SECRET: keys.secret },
  },
);
let errors = "";
webExt.stderr.on("data", (chunk) => {
  errors += chunk;
  process.stderr.write(chunk);
});
webExt.on("exit", (code) => {
  if (code !== 0 && /already exists/i.test(errors)) {
    console.log(
      `\nNothing is wrong: Mozilla already has version ${version}, from an earlier run that was`,
      `\nstopped before it downloaded the signed file. Either skip it (the extension you have may be`,
      `\nnew enough), or download it: https://addons.mozilla.org/developers/addons → Moltrex →`,
      `\nManage Status & Versions → ${version}. The next commit gets a new version.`,
    );
  } else if (code === 0) {
    console.log(`\nSigned. Open the .xpi in ${ARTIFACTS} with Firefox (or drag it onto about:addons).`);
  } else if (remembered) {
    console.log(
      "\nIf Mozilla said the key is invalid or unauthorized, the remembered keys were revoked or replaced.",
      "\nRun `npm run sign:firefox -- --new-keys` to paste the new ones.",
    );
  }
  process.exit(code ?? 1);
});
