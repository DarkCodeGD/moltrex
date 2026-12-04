// SPDX-License-Identifier: GPL-3.0-or-later
// The background's answers to the extension's own pages (the toolbar popup and the options
// page, D58). The pages never open a port of their own: they ask the background, which uses the
// one Bridge, so a popup never starts a second session and every page sees the same rules.
//
//   page ── runtime.sendMessage({moltrex: "look" | "change" | "catching" | "start" | "show"})
//        ◄─ PageReply: the connection, the rules, the status (popup) and any problem
//
// Nothing here touches browser globals; background.ts gives it the bridge and the stores.

import { BridgeError } from "../bridge";
import type { Envelope, Welcome } from "../protocol";
import { type Rules, type When, asRules } from "../rules";
import { type Connection, type Status, asStatus, connectionOf, whenForCatching } from "./model";

/** What the pages may change, as the protocol's `set_rules` names it (PROTOCOL.md). The app
 * checks every value; this side only passes known keys on. */
export const RULE_KEYS = [
  "when", "min_size", "skip_types", "sites", "bypass_key", "context_menu", "private_windows",
] as const;
export type RuleChanges = Partial<Record<(typeof RULE_KEYS)[number], unknown>>;

export type PageRequest =
  | { moltrex: "look"; status?: boolean }
  | { moltrex: "change"; changes: RuleChanges }
  | { moltrex: "catching"; on: boolean }
  | { moltrex: "start" }
  | { moltrex: "show" };

export interface PageReply {
  connection: Connection;
  /** Moltrex's version when connected ("Connected to Moltrex 0.4"). */
  appVersion: string | null;
  /** The rules: fresh from the app when connected, else the cached copy the catcher uses. */
  rules: Rules;
  /** What's downloading, when asked for (the popup) and connected. */
  status: Status | null;
  /** Why the request didn't do what it asked, in the app's or browser's own words. `field`
   * names the rule the app refused (`invalid`). */
  problem: { message: string; field: string | null } | null;
}

export interface PageServiceDeps {
  bridge: {
    readonly welcome: Welcome | null;
    open(options: { start?: boolean }): Promise<Welcome>;
    request(type: string, fields?: Record<string, unknown>, options?: { start?: boolean }): Promise<Envelope>;
  };
  rules: { get(): Promise<Rules>; set(rules: Rules): Promise<void> };
  /** The `when` the "Catch downloads" switch goes back to when turned on again. */
  remembered: { get(): Promise<When | null>; set(when: When): Promise<void> };
}

export class PageService {
  constructor(private readonly deps: PageServiceDeps) {}

  async handle(request: PageRequest): Promise<PageReply> {
    switch (request.moltrex) {
      case "look":
        return this.look(request.status === true);
      case "change":
        return this.change(request.changes);
      case "catching":
        return this.catching(request.on);
      case "start":
        return this.start();
      case "show":
        return this.show();
    }
  }

  /** Never starts Moltrex: opening the popup or the options page mustn't launch the app. */
  private async look(withStatus: boolean): Promise<PageReply> {
    try {
      if (withStatus) {
        const reply = await this.deps.bridge.request("get_status", {}, { start: false });
        return this.reply("connected", { status: asStatus(reply) });
      }
      await this.deps.bridge.open({ start: false });
      return this.reply("connected");
    } catch (error) {
      return this.failed(error);
    }
  }

  private async change(changes: RuleChanges): Promise<PageReply> {
    try {
      const reply = await this.deps.bridge.request("set_rules", { changes }, { start: false });
      const rules = asRules(reply.rules);
      if (rules !== null) await this.deps.rules.set(rules);
      return this.reply("connected");
    } catch (error) {
      return this.failed(error);
    }
  }

  private async catching(on: boolean): Promise<PageReply> {
    const current = await this.deps.rules.get();
    if (!on && current.when !== "leave") await this.deps.remembered.set(current.when);
    return this.change({ when: whenForCatching(on, await this.deps.remembered.get()) });
  }

  /** "Start Moltrex": the host starts it in the tray and waits for it (up to 10 s). */
  private async start(): Promise<PageReply> {
    try {
      await this.deps.bridge.open({ start: true });
      return this.reply("connected");
    } catch (error) {
      return this.failed(error);
    }
  }

  /** "Open Moltrex": its window, starting it first if it isn't running. */
  private async show(): Promise<PageReply> {
    try {
      await this.deps.bridge.request("show", {}, { start: true });
      return this.reply("connected");
    } catch (error) {
      return this.failed(error);
    }
  }

  private async failed(error: unknown): Promise<PageReply> {
    if (!(error instanceof BridgeError)) {
      const message = error instanceof Error ? error.message : String(error);
      return this.reply("stopped", { problem: { message, field: null } });
    }
    // The app refused a change: it's running, and says which rule and why.
    const connection = error.code === "invalid" ? "connected" : connectionOf(error.code, error.message);
    const field = typeof error.reply?.field === "string" ? error.reply.field : null;
    return this.reply(connection, { problem: { message: error.message, field } });
  }

  private async reply(
    connection: Connection,
    extra: Partial<Pick<PageReply, "status" | "problem">> = {},
  ): Promise<PageReply> {
    const welcome = connection === "connected" ? this.deps.bridge.welcome : null;
    return {
      connection,
      appVersion: welcome?.app_version ?? null,
      rules: await this.deps.rules.get(),
      status: extra.status ?? null,
      problem: extra.problem ?? null,
    };
  }
}

/** A page's request, checked: the background answers nothing else. */
export function asPageRequest(value: unknown): PageRequest | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  switch (v.moltrex) {
    case "look":
      return { moltrex: "look", status: v.status === true };
    case "start":
    case "show":
      return { moltrex: v.moltrex };
    case "catching":
      return typeof v.on === "boolean" ? { moltrex: "catching", on: v.on } : null;
    case "change": {
      if (typeof v.changes !== "object" || v.changes === null || Array.isArray(v.changes)) return null;
      const given = v.changes as Record<string, unknown>;
      const changes: RuleChanges = {};
      for (const key of RULE_KEYS) if (key in given) changes[key] = given[key];
      return Object.keys(changes).length ? { moltrex: "change", changes } : null;
    }
    default:
      return null;
  }
}

/** Only the extension's own pages may ask: not a content script running inside a web page
 * (it shares the extension's id, but its `url` is the page's). */
export function fromOwnPage(sender: { id?: string; url?: string }, ownId: string, ownOrigin: string): boolean {
  return sender.id === ownId && typeof sender.url === "string" && sender.url.startsWith(ownOrigin);
}
