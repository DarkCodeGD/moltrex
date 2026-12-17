// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's side of the browser protocol, v1 (docs/PROTOCOL.md, D59). The app checks
// everything it receives; these types are what the extension sends and the little it relies on
// in what comes back. Everything from the app is still checked at runtime before use, because
// the types only describe what a well-behaved app sends.

import identity from "../identity.json";

/** The native-messaging host's name, as registered by Moltrex's manifests (D60). */
export const HOST = identity.host;
export const VERSION = 1;
export const ACCEPTS: readonly number[] = [VERSION];
export const CLIENT = "moltrex-extension";
/** What this extension can receive (`hello.features`). */
export const FEATURES: readonly string[] = ["open_page"];

export type Browser = "firefox" | "chromium";

/** Every message: `id` on a request, `re` on a reply, neither on an event. */
export interface Envelope {
  v: number;
  type: string;
  id?: number;
  re?: number;
  [field: string]: unknown;
}

export type ErrorCode =
  | "bad_request"
  | "unsupported"
  | "version"
  | "invalid"
  | "not_running"
  | "unreachable"
  | "failed";

const ERROR_CODES: ReadonlySet<string> = new Set<ErrorCode>([
  "bad_request", "unsupported", "version", "invalid", "not_running", "unreachable", "failed",
]);

/** The `welcome` fields the extension uses. */
export interface Welcome {
  protocol: number;
  app_version: string;
  features: string[];
  rules: Record<string, unknown> | null;
}

/** The largest id either side may use (2⁵³−1): JSON numbers stay exact up to here. */
export const MAX_ID = Number.MAX_SAFE_INTEGER;

/** A message from the app, or null if it isn't one (golden rule 5: nothing is trusted). */
export function asEnvelope(message: unknown): Envelope | null {
  if (typeof message !== "object" || message === null || Array.isArray(message)) return null;
  const m = message as Record<string, unknown>;
  if (typeof m.v !== "number" || typeof m.type !== "string") return null;
  for (const key of ["id", "re"] as const) {
    const value = m[key];
    if (value !== undefined && !(Number.isSafeInteger(value) && (value as number) >= 1)) return null;
  }
  return m as Envelope;
}

export function errorCode(message: Envelope): ErrorCode {
  return typeof message.code === "string" && ERROR_CODES.has(message.code)
    ? (message.code as ErrorCode)
    : "failed";
}

export function asWelcome(message: Envelope): Welcome | null {
  const { protocol, app_version: appVersion, features, rules } = message;
  if (message.type !== "welcome" || typeof protocol !== "number" || !ACCEPTS.includes(protocol)) {
    return null;
  }
  return {
    protocol,
    app_version: typeof appVersion === "string" ? appVersion : "?",
    features: Array.isArray(features) ? features.filter((f) => typeof f === "string") : [],
    rules: typeof rules === "object" && rules !== null && !Array.isArray(rules)
      ? (rules as Record<string, unknown>)
      : null,
  };
}
