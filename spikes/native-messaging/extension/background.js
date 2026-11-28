// SPDX-License-Identifier: GPL-3.0-or-later
// Phase 0 spike: on startup, send one message to the native host and log the reply.
const api = globalThis.browser ?? globalThis.chrome;
const browserName = navigator.userAgent.includes("Firefox") ? "firefox" : "chromium";
api.runtime
  .sendNativeMessage("moltrex.spike", { hello: "moltrex", from: browserName, ua: navigator.userAgent })
  .then((reply) => console.log("moltrex spike reply:", JSON.stringify(reply)))
  .catch((err) => console.error("moltrex spike FAILED:", String(err)));
