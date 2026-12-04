// SPDX-License-Identifier: GPL-3.0-or-later
// What the toolbar popup and the options page show, worked out without the DOM, so every rule
// here is tested (D58, docs/DESIGN.md "The browser"). The pages only draw what these return.

import { type Rules, type SiteRule, type When, siteOf, siteRule } from "../rules";

// --- the connection ------------------------------------------------------------------------------

/** What the pages say about Moltrex: running and reached, installed but not running, or not
 * found at all (no native-messaging manifest for this browser, D60). */
export type Connection = "connected" | "stopped" | "missing";

/** How a failed request reads to the user. The host says `not_running` itself; a browser that
 * finds no host (or a host that isn't for this extension) only says so in its own words. */
export function connectionOf(code: string, message: string): Connection {
  if (code === "not_running") return "stopped";
  // Chrome: "Specified native messaging host not found." / "Access to the specified native
  // messaging host is forbidden." Firefox: "No such native application io.github...".
  if (/host not found|no such native application|host is forbidden/i.test(message)) return "missing";
  return "stopped";
}

// --- this tab's site ---------------------------------------------------------------------------

export type SiteMode = "ask" | "always" | "never";

export interface SiteChoice {
  /** The site the choice is about: the rule's own site when a rule covers this tab's host
   * (a rule on example.org covers files.example.org), else the tab's site. */
  site: string;
  mode: SiteMode;
}

/** The popup's site, from the active tab's address: web pages only (not about:, file: or the
 * browser's own pages), without "www.", as `siteOf` and the app's `question.site_of` have it. */
export function tabSite(url: string | undefined): string {
  if (!url || !/^https?:\/\//i.test(url)) return "";
  return siteOf(url);
}

export function siteChoice(rules: Rules, site: string): SiteChoice {
  const rule = siteRule(rules, site);
  return rule ? { site: rule.site, mode: rule.mode } : { site, mode: "ask" };
}

/** The whole `sites` list after choosing `mode` for `site` ("ask": no rule for it). Any rule
 * for exactly that site is replaced, in both lists, so the choice is the only one left. */
export function sitesWith(rules: Rules, site: string, mode: SiteMode): SiteRule[] {
  const others = rules.sites.filter((rule) => rule.site !== site);
  return mode === "ask" ? others : [...others, { site, mode }];
}

/** A site typed into the options page, as the app will store it, or "" if it isn't one: a bare
 * host name (a pasted address is cut down to its host), lower case, without "www.". */
export function cleanSite(typed: string): string {
  let text = typed.trim().toLowerCase();
  if (/^[a-z][a-z0-9+.-]*:\/\//.test(text)) {
    try {
      text = new URL(text).hostname;
    } catch {
      return "";
    }
  }
  text = text.replace(/^www\./, "").replace(/\.$/, "");
  const label = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
  const labels = text.split(".");
  return text.length <= 253 && labels.length >= 1 && labels.every((l) => label.test(l)) ? text : "";
}

/** A file type typed into the options page: ".DOCX" and "docx" are both "docx". "" if it
 * isn't one, by the app's own check (`core.settings._FILE_TYPE`). */
export function cleanType(typed: string): string {
  const text = typed.trim().replace(/^\.+/, "").toLowerCase();
  return /^[a-z0-9][a-z0-9+_-]{0,31}$/.test(text) ? text : "";
}

// --- the "Catch downloads" switch --------------------------------------------------------------

export function catching(rules: Rules): boolean {
  return rules.when !== "leave";
}

/** The `when` the switch sets. Off is "leave"; on goes back to what it was before (remembered
 * when it was turned off), else "ask", so turning it off and on loses nothing. */
export function whenForCatching(on: boolean, remembered: When | null): When {
  if (!on) return "leave";
  return remembered === "take" ? "take" : "ask";
}

/** The line under the switch, in the words of what will happen. */
export function catchLine(rules: Rules): string {
  if (rules.when === "leave") {
    // A site's rule comes before `when` (PROTOCOL.md, D65), so Always sites still go to Moltrex.
    return rules.sites.some((rule) => rule.mode === "always")
      ? "Off: downloads stay in the browser, except from sites set to Always."
      : "Off: everything stays in the browser until you turn it back on.";
  }
  // A threshold reads as typed in the options page ("1 MB"), not as a measured size ("1.00 MB").
  // A non-breaking space keeps "1 MB" on one line.
  const over = rules.min_size > 0 ? ` over ${megabytes(rules.min_size)}\u00a0MB` : "";
  return rules.when === "take"
    ? `Downloads${over} go straight to Moltrex.`
    : `Moltrex asks about each download${over}.`;
}

export function siteLine(mode: SiteMode, when: When): string {
  if (mode === "always") return "Downloads from this site go straight to Moltrex.";
  if (mode === "never") return "Downloads from this site stay in the browser.";
  return when === "take"
    ? "No rule for this site: Moltrex takes its downloads, as for any site."
    : "Moltrex asks before it takes a download from this site.";
}

// --- what Moltrex is downloading (get_status) --------------------------------------------------

export interface StatusDownload {
  id: string;
  name: string;
  state: string;
  done: number;
  total: number | null;
  speed: number;
  eta: number | null;
}

export interface Status {
  speed: number;
  downloads: StatusDownload[];
}

/** A `status` reply, checked (golden rule 5), or null. A download that isn't well formed is
 * left out rather than failing the whole list. */
export function asStatus(value: unknown): Status | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  if (!isCount(v.speed) || !Array.isArray(v.downloads)) return null;
  const downloads: StatusDownload[] = [];
  for (const raw of v.downloads.slice(0, 20)) {
    if (typeof raw !== "object" || raw === null) continue;
    const d = raw as Record<string, unknown>;
    if (typeof d.id !== "string" || typeof d.name !== "string" || typeof d.state !== "string") continue;
    if (!isCount(d.done) || !isCount(d.speed)) continue;
    downloads.push({
      id: d.id,
      name: d.name,
      state: d.state,
      done: d.done,
      total: isCount(d.total) ? d.total : null,
      speed: d.speed,
      eta: isCount(d.eta) ? d.eta : null,
    });
  }
  return { speed: v.speed, downloads };
}

/** How a download's row looks: `tone` picks the colour (active: molten, quiet: text2,
 * error: crimson, done: gold). */
export interface DownloadLine {
  id: string;
  name: string;
  percent: number;
  detail: string;
  tone: "active" | "quiet" | "error" | "done";
}

/** The popup has room for this many rows: browsers cap a popup at about 600 px, and the
 * buttons under the list must stay in view. The rest is counted, not listed. */
export const POPUP_ROWS = 3;

/** The rows the popup shows, and how many it leaves to "and N more". With a notice at the top
 * (D71) it shows one row fewer, so Open Moltrex stays inside the browser's 600 px popup. */
export function popupRows(
  downloads: StatusDownload[],
  { notice = false } = {},
): { lines: DownloadLine[]; more: number } {
  const rows = notice ? POPUP_ROWS - 1 : POPUP_ROWS;
  return {
    lines: downloads.slice(0, rows).map(downloadLine),
    more: Math.max(0, downloads.length - rows),
  };
}

export function downloadLine(d: StatusDownload): DownloadLine {
  const percent = d.total ? Math.floor(Math.min(1, d.done / d.total) * 100) : 0;
  const line = (detail: string, tone: DownloadLine["tone"]): DownloadLine =>
    ({ id: d.id, name: d.name, percent: d.state === "done" ? 100 : percent, detail, tone });
  switch (d.state) {
    case "downloading": {
      const parts = [speed(d.speed), d.eta === null ? "" : `about ${eta(d.eta)} left`].filter(Boolean);
      return line(parts.join(" · ") || "Starting", "active");
    }
    case "waiting":
      return line("Up next", "quiet");
    case "paused":
      return line("Paused", "quiet");
    case "failed":
      return line("Needs attention", "error");
    case "done":
      return line("Finished", "done");
    default: // a state a newer app added (PROTOCOL.md: show it as plain text)
      return line(d.state, "quiet");
  }
}

// --- numbers, as the app writes them (moltrex/ui/format.py) ------------------------------------

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** Bytes as people read them, 1024-based like the app's window: "2.40 GB", "412 MB". */
export function size(n: number): string {
  let value = Math.max(n, 0);
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  if (unit === 0) return `${Math.floor(value)} B`;
  if (value >= 1000 && unit < UNITS.length - 1) {
    value /= 1024; // "0.98 GB" reads better than "1010 MB"
    unit += 1;
  }
  const digits = value < 10 ? 2 : value < 100 ? 1 : 0;
  return `${value.toFixed(digits)} ${UNITS[unit]}`;
}

/** "18.4 MB/s"; nothing at all when stalled. */
export function speed(bytesPerSecond: number): string {
  return bytesPerSecond < 1 ? "" : `${size(bytesPerSecond)}/s`;
}

/** Time left, short and calm: "50 s", "4 min", "1 h 5 min", "over a day". */
export function eta(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return `${Math.max(s, 1)} s`;
  const minutes = Math.round(s / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours >= 24) return "over a day";
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

/** The options page's "Skip small files" box works in MB (1024 × 1024 bytes, as the app's
 * default of 1024 KiB reads "1 MB"). */
export function megabytes(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  return Number.isInteger(mb) ? String(mb) : mb.toFixed(2).replace(/\.?0+$/, "");
}

/** Bytes from what was typed in MB, or null if it isn't a size: the app stores whole KiB. */
export function bytesFromMegabytes(typed: string): number | null {
  const text = typed.trim().replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(text)) return null;
  const kib = Math.round(Number(text) * 1024);
  return kib <= 100_000_000 ? kib * 1024 : null;
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}
