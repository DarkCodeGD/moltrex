// SPDX-License-Identifier: GPL-3.0-or-later
// The owner's AMO API keys for `npm run sign:firefox` (D66): asked for once, with prompts that say
// what to paste, then remembered in a file only their account can read, outside the repository.
//
//   environment (WEB_EXT_API_KEY / WEB_EXT_API_SECRET) ─► used as they are, nothing saved
//   else the saved file                                ─► used
//   else ask in the terminal, then offer to save       ─► used
//
// The file is `$XDG_CONFIG_HOME/moltrex-dev/amo-keys.json` (~/.config by default): folder 0700,
// file 0600, the way SSH keeps its keys. A yearly reset loses it, and that's fine: the script
// asks again, and Mozilla hands out a new pair in a minute.
import { chmodSync, existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";
import readline from "node:readline";

export const KEYS_PAGE = "https://addons.mozilla.org/developers/addon/api/key/";

/** Where the keys are remembered. */
export function keysPath(env = process.env) {
  const config = env.XDG_CONFIG_HOME && isAbsolute(env.XDG_CONFIG_HOME) ? env.XDG_CONFIG_HOME : join(homedir(), ".config");
  return join(config, "moltrex-dev", "amo-keys.json");
}

/** AMO's "JWT issuer" looks like `user:12345678:123`. */
export function validIssuer(value) {
  return /^user:\d+:\d+$/.test(value);
}

/** AMO's "JWT secret": a long run of letters and digits, never the issuer. */
export function validSecret(value) {
  return /^[A-Za-z0-9]{32,128}$/.test(value);
}

/** The saved keys, or null when there are none (or the file isn't ours any more). A file others
 * could read is tightened back to 0600 first. */
export function readKeys(path = keysPath()) {
  if (!existsSync(path)) return null;
  if ((statSync(path).mode & 0o077) !== 0) chmodSync(path, 0o600);
  try {
    const { issuer, secret } = JSON.parse(readFileSync(path, "utf8"));
    return validIssuer(issuer) && validSecret(secret) ? { issuer, secret } : null;
  } catch {
    return null;
  }
}

export function saveKeys(keys, path = keysPath()) {
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  chmodSync(dirname(path), 0o700);
  writeFileSync(path, `${JSON.stringify(keys, null, 2)}\n`, { mode: 0o600 });
  chmodSync(path, 0o600); // also when it existed with looser bits
}

export function forgetKeys(path = keysPath()) {
  rmSync(path, { force: true });
}

// --- asking in the terminal -----------------------------------------------------------------------

function askVisible(prompt) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise((resolve) => rl.question(prompt, (answer) => { rl.close(); resolve(answer.trim()); }));
}

/** Read a line without echoing it: the secret never shows on screen or in the scrollback. */
function askHidden(prompt) {
  return new Promise((resolve) => {
    const { stdin, stdout } = process;
    let value = "";
    const finish = (answer) => {
      stdin.off("data", onData);
      stdin.setRawMode(false);
      stdin.pause();
      stdout.write("\n");
      resolve(answer);
    };
    const onData = (chunk) => {
      for (const ch of chunk.replace(/\x1b\[20[01]~/g, "")) { // a terminal's paste brackets
        if (ch === "\r" || ch === "\n") return finish(value.trim());
        if (ch === "\u0003") { finish(""); process.exit(130); } // Ctrl+C
        value = ch === "\u007f" || ch === "\b" ? value.slice(0, -1) : value + ch;
      }
    };
    stdout.write(prompt);
    stdin.setRawMode(true);
    stdin.setEncoding("utf8");
    stdin.resume();
    stdin.on("data", onData);
  });
}

/** Ask for both keys, checking each, then offer to remember them. */
export async function askKeys(path = keysPath()) {
  console.log(`\nMozilla's API keys are needed to sign the add-on. Open ${KEYS_PAGE}`);
  console.log(`(log in, then "Generate new credentials" if you don't see a secret).\n`);
  let issuer = "";
  while (!validIssuer(issuer)) {
    issuer = await askVisible("Paste the JWT issuer (it starts with user:), then Enter: ");
    if (!validIssuer(issuer)) console.log("  That isn't the JWT issuer. It looks like user:12345678:123.");
  }
  let secret = "";
  while (!validSecret(secret)) {
    secret = await askHidden("Paste the JWT secret, then Enter (it stays hidden): ");
    if (validIssuer(secret)) console.log("  That's the issuer again. The secret is the long one below it.");
    else if (!validSecret(secret)) console.log("  That doesn't look like the JWT secret: a long run of letters and digits.");
  }
  console.log(`  Got it (${secret.length} characters).`);
  const keep = await askVisible("Remember them on this computer, so you're not asked again? [Y/n] ");
  if (!/^n/i.test(keep)) {
    saveKeys({ issuer, secret }, path);
    console.log("  Remembered, readable only by you. Next time it won't ask.\n");
  }
  return { issuer, secret };
}
