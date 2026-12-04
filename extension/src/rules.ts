// SPDX-License-Identifier: GPL-3.0-or-later
// The browser rules (D58) as the extension holds them: a cached copy of the app's, and the
// verdict they give a download, so a catch is decided at once, without a round trip.
//
// The order is PROTOCOL.md's "How the rules decide" (D65), the same as the app's
// `moltrex.browser.catching.judge`. Both run docs/protocol-rules-cases.json, so they never
// disagree:
//
//   1. a private window, unless `private_windows`          -> leave
//   2. the site's rule (longest match; never beats always) -> never: leave, always: take
//   3. `when` is "leave"                                   -> leave
//   4. a file type in `skip_types`                         -> leave
//   5. a known size under `min_size`                       -> leave
//   6. `when`                                              -> "take" or "ask"

export type When = "ask" | "take" | "leave";
export type Action = When;

export interface SiteRule {
  site: string;
  mode: "always" | "never";
}

export interface Rules {
  rev: number;
  when: When;
  min_size: number;
  skip_types: string[];
  sites: SiteRule[];
  bypass_key: "alt" | "shift" | "ctrl+alt" | "none";
  context_menu: boolean;
  private_windows: boolean;
}

/** What the extension assumes before it has ever heard from Moltrex: the app's defaults.
 * (`rev` 0: any rules the app sends replace these.) */
export const DEFAULT_RULES: Readonly<Rules> = Object.freeze({
  rev: 0,
  when: "ask",
  min_size: 1024 * 1024,
  skip_types: ["pdf", "ics", "json"],
  sites: [],
  bypass_key: "alt",
  context_menu: true,
  private_windows: false,
});

/** The parts of a download the rules look at (a subset of the protocol's descriptor). */
export interface Judged {
  url: string;
  final_url?: string | null;
  referrer?: string | null;
  page_url?: string | null;
  filename?: string | null;
  size?: number | null;
  private?: boolean;
}

export interface Verdict {
  action: Action;
  site: string;
}

export function judge(rules: Rules, download: Judged): Verdict {
  const site = siteOf(download.url, download.page_url ?? "", download.referrer ?? "");
  const verdict = (action: Action): Verdict => ({ action, site });
  if (download.private === true && !rules.private_windows) return verdict("leave");
  const mode = siteMode(rules, site);
  if (mode === "never") return verdict("leave");
  if (mode === "always") return verdict("take");
  if (rules.when === "leave") return verdict("leave");
  const kind = fileType(download.filename ?? null, download.final_url || download.url);
  if (kind && rules.skip_types.includes(kind)) return verdict("leave");
  const size = download.size ?? null;
  if (size !== null && size < rules.min_size) return verdict("leave");
  return verdict(rules.when === "take" ? "take" : "ask");
}

/** The site a download belongs to, as people think of it: the page it was clicked on, else the
 * referrer, else the file's own host, without "www." (the app's `question.site_of`). */
export function siteOf(url: string, pageUrl = "", referrer = ""): string {
  for (const candidate of [pageUrl, referrer, url]) {
    const host = hostOf(candidate);
    if (host) return host.replace(/^www\./, "");
  }
  return "";
}

export function siteMode(rules: Rules, site: string): "always" | "never" | null {
  return siteRule(rules, site)?.mode ?? null;
}

/** The rule that decides for `site`: the longest listed site that covers it, "never" winning a
 * tie. The popup shows and edits this one, so it changes what really applies. */
export function siteRule(rules: Rules, site: string): SiteRule | null {
  let best: SiteRule | null = null;
  for (const rule of rules.sites) {
    if (!covers(rule.site, site)) continue;
    const longer = best === null || rule.site.length > best.site.length;
    const tieGoesToNever = best !== null && rule.site.length === best.site.length && rule.mode === "never";
    if (longer || tieGoesToNever) best = rule;
  }
  return best;
}

export function covers(rule: string, site: string): boolean {
  const s = site.toLowerCase();
  const r = rule.toLowerCase();
  return s === r || s.endsWith(`.${r}`);
}

/** The extension `skip_types` compares, lower case: from the browser's name for the file,
 * else the address's last path segment. "" when there is none. */
export function fileType(filename: string | null, url: string): string {
  let name = filename ?? "";
  if (!name) {
    try {
      const path = new URL(url).pathname;
      name = decodeURIComponent(path.slice(path.lastIndexOf("/") + 1));
    } catch {
      name = "";
    }
  }
  const dot = name.lastIndexOf(".");
  if (dot < 0) return "";
  const stem = name.slice(0, dot);
  const ext = name.slice(dot + 1);
  return stem.replace(/\./g, "") && ext ? ext.toLowerCase() : "";
}

/** Rules from the app, or null if they aren't well-formed (golden rule 5: checked, not
 * trusted). Unknown fields are ignored, so a newer app's rules still load. */
export function asRules(value: unknown): Rules | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const r = value as Record<string, unknown>;
  const whens: readonly unknown[] = ["ask", "take", "leave"];
  const keys: readonly unknown[] = ["alt", "shift", "ctrl+alt", "none"];
  if (
    !Number.isSafeInteger(r.rev) || (r.rev as number) < 0 ||
    !whens.includes(r.when) ||
    !Number.isSafeInteger(r.min_size) || (r.min_size as number) < 0 ||
    !isStrings(r.skip_types) ||
    !Array.isArray(r.sites) || !r.sites.every(isSiteRule) ||
    !keys.includes(r.bypass_key) ||
    typeof r.context_menu !== "boolean" ||
    typeof r.private_windows !== "boolean"
  ) {
    return null;
  }
  return {
    rev: r.rev as number,
    when: r.when as When,
    min_size: r.min_size as number,
    skip_types: (r.skip_types as string[]).map((t) => t.toLowerCase()),
    sites: (r.sites as SiteRule[]).map((s) => ({ site: s.site.toLowerCase(), mode: s.mode })),
    bypass_key: r.bypass_key as Rules["bypass_key"],
    context_menu: r.context_menu,
    private_windows: r.private_windows,
  };
}

function isStrings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((v) => typeof v === "string");
}

function isSiteRule(value: unknown): value is SiteRule {
  if (typeof value !== "object" || value === null) return false;
  const s = value as Record<string, unknown>;
  return typeof s.site === "string" && (s.mode === "always" || s.mode === "never");
}

function hostOf(url: string): string {
  if (!url) return "";
  try {
    return new URL(url).hostname.toLowerCase();
  } catch {
    return "";
  }
}
