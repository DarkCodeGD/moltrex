// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's background: an event page in Firefox, a service worker in Chromium. It holds
// the one Bridge to Moltrex; the download catching (Phase 3) is wired here as it lands.

import { Bridge, BridgeError } from "./bridge";
import type { Browser } from "./protocol";

const browserFamily: Browser = navigator.userAgent.includes("Firefox") ? "firefox" : "chromium";

export const bridge = new Bridge({
  connect: (host) => chrome.runtime.connectNative(host),
  lastError: () => chrome.runtime.lastError?.message,
  browser: browserFamily,
  version: chrome.runtime.getManifest().version,
});

/** Dev builds only: say hello once, never starting Moltrex, so `npm run dev:*` shows at once
 * whether this browser reaches the app. Release builds drop this code entirely. */
async function devProbe(): Promise<void> {
  try {
    const welcome = await bridge.open({ start: false });
    console.info(`Moltrex dev: connected to Moltrex ${welcome.app_version} (protocol ${welcome.protocol}).`);
  } catch (error) {
    const why = error instanceof BridgeError ? `${error.code}: ${error.message}` : String(error);
    console.warn(`Moltrex dev: no connection to Moltrex (${why})`);
  } finally {
    bridge.close();
  }
}

if (__DEV__) void devProbe();
