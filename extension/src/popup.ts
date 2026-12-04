// SPDX-License-Identifier: GPL-3.0-or-later
// The toolbar popup (D58, docs/DESIGN.md "The browser"): connected, not running or not
// installed; the "Catch downloads" switch; this site's Ask · Always · Never; what Moltrex is
// downloading; Open Moltrex and Rules…. Everything it shows comes from pages/model.ts.
//
// While it's open and connected it asks for the status once a second (PROTOCOL.md
// `get_status`). Not connected, it doesn't ask again on its own: each look at an app that isn't
// running starts the native host once, and "Start Moltrex" is one click away.

import { ask, byId, el, setSwitch } from "./pages/dom";
import {
  type SiteMode, catchLine, catching, popupRows, siteChoice, siteLine, sitesWith, tabSite,
} from "./pages/model";
import type { PageReply, PageRequest } from "./pages/service";
import { browserNotices } from "./notice";

const STATUS_EVERY_MS = 1000;

let tabHost = "";
let last: PageReply | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let busy = false; // a click's request is out: don't let a status reply draw over it

const views = { connected: byId("connected"), stopped: byId("stopped"), missing: byId("missing") };
const modeButtons = [...document.querySelectorAll<HTMLButtonElement>(".segmented button")];

function draw(reply: PageReply | null): void {
  last = reply;
  const connection = reply?.connection ?? "stopped";
  for (const [name, view] of Object.entries(views)) view.hidden = name !== connection;
  byId("dot").classList.toggle("on", connection === "connected");
  byId("status-word").textContent =
    connection === "connected" ? "Connected" : connection === "stopped" ? "Not running" : "Not installed";
  if (reply === null || connection !== "connected") {
    byId("start-problem").hidden = true;
    return;
  }
  const { rules } = reply;

  setSwitch(byId("catch"), catching(rules));
  byId("catch-line").textContent = catchLine(rules);

  const choice = siteChoice(rules, tabHost);
  byId("site-block").hidden = tabHost === "";
  byId("no-site").hidden = tabHost !== "";
  byId("site-name").textContent = `· ${choice.site}`;
  for (const button of modeButtons) button.setAttribute("aria-pressed", String(button.dataset.mode === choice.mode));
  byId("site-line").textContent = siteLine(choice.mode, rules.when);

  const downloads = reply.status?.downloads ?? [];
  const { lines, more } = popupRows(downloads, { notice: !byId("notice").hidden });
  const active = downloads.filter((d) => d.state === "downloading").length;
  byId("now-label").textContent = active ? `Downloading now · ${active}` : "In Moltrex";
  byId("nothing").hidden = lines.length > 0;
  byId("more").hidden = more === 0;
  byId("more").textContent = more === 1 ? "and 1 more in Moltrex" : `and ${more} more in Moltrex`;
  byId("downloads").replaceChildren(...lines.map((line) =>
    el("li", { className: `tone-${line.tone}` },
      el("span", { className: "name", text: line.name, attrs: { title: line.name } }),
      el("span", { className: "track", attrs: { "aria-hidden": "true" } },
        fill(line.percent)),
      el("span", { className: "detail", text: line.detail }))));

  const problem = byId("problem");
  problem.hidden = reply.problem === null;
  problem.textContent = reply.problem?.message ?? "";
}

function fill(percent: number): HTMLElement {
  const bar = el("span", { className: "fill" });
  bar.style.width = `${percent}%`;
  return bar;
}

/** Ask for the status, draw it, and ask again in a second while connected. */
async function refresh(): Promise<void> {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  const reply = await ask({ moltrex: "look", status: true });
  if (!busy) draw(reply);
  if (reply?.connection === "connected") timer = setTimeout(() => void refresh(), STATUS_EVERY_MS);
}

/** A click: send it, draw what came back, then carry on refreshing. */
async function act(request: PageRequest, button?: HTMLButtonElement): Promise<PageReply | null> {
  busy = true;
  if (button) button.disabled = true;
  try {
    const reply = await ask(request);
    draw(reply);
    return reply;
  } finally {
    busy = false;
    if (button) button.disabled = false;
  }
}

byId("catch").addEventListener("click", () => {
  if (last) void act({ moltrex: "catching", on: !catching(last.rules) });
});

for (const button of modeButtons) {
  button.addEventListener("click", () => {
    if (!last) return;
    const choice = siteChoice(last.rules, tabHost);
    const mode = button.dataset.mode as SiteMode;
    if (mode === choice.mode) return;
    void act({ moltrex: "change", changes: { sites: sitesWith(last.rules, choice.site, mode) } });
  });
}

byId("open").addEventListener("click", async (event) => {
  const reply = await act({ moltrex: "show" }, event.currentTarget as HTMLButtonElement);
  if (reply?.connection === "connected" && reply.problem === null) window.close();
});

byId("rules").addEventListener("click", () => {
  void chrome.runtime.openOptionsPage();
  window.close();
});

byId("start").addEventListener("click", async (event) => {
  const button = event.currentTarget as HTMLButtonElement;
  button.textContent = "Starting Moltrex…";
  const reply = await act({ moltrex: "start" }, button);
  button.textContent = "Start Moltrex";
  if (reply?.connection === "connected") {
    void refresh();
  } else {
    const problem = byId("start-problem");
    problem.hidden = false;
    problem.textContent = reply?.problem?.message
      ? `It didn’t start: ${reply.problem.message}`
      : "It didn’t start. Try starting Moltrex from your app menu.";
  }
});

byId<HTMLAnchorElement>("install").href = chrome.runtime.getManifest().homepage_url ?? "https://github.com/DarkCodeGD/moltrex";

/** Why the browser kept a download, if it did since the popup was last opened (D71). Shown
 * this once: opening the popup is seeing it, so the toolbar's "!" goes too. */
async function showNotice(): Promise<void> {
  const notice = await browserNotices().take();
  byId("notice").hidden = notice === null;
  byId("notice-text").textContent = notice?.text ?? "";
  byId("notice").title = notice?.text ?? ""; // all of it, when three lines cut it short
}

async function main(): Promise<void> {
  await showNotice(); // first: the list's length depends on it
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabHost = tabSite(tab?.url);
  await refresh();
}

void main();
