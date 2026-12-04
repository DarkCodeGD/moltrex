// SPDX-License-Identifier: GPL-3.0-or-later
// The options page (D58, docs/DESIGN.md "The browser"): the same rules as Moltrex's
// Settings → Browser, read and changed through the app. Each change saves as it's made. With
// Moltrex not running (or not installed) the page says so and its controls rest, since the
// rules live in Moltrex and nothing here could save them.
//
// It looks again when the tab comes back into focus, and redraws when the app pushes new rules
// (they land in storage.local through the background, background.ts `keepRules`).

import { ask, byId, el, setSwitch } from "./pages/dom";
import { bytesFromMegabytes, cleanSite, cleanType, megabytes } from "./pages/model";
import type { PageReply, RuleChanges } from "./pages/service";
import { type Rules, asRules } from "./rules";

let last: PageReply | null = null;

const form = byId<HTMLFieldSetElement>("form");
const minSize = byId<HTMLInputElement>("min-size");
const newType = byId<HTMLInputElement>("new-type");
const newSite = byId<HTMLInputElement>("new-site");
const bypass = byId<HTMLSelectElement>("bypass");
const version = chrome.runtime.getManifest().version;

function draw(reply: PageReply | null): void {
  last = reply;
  const connection = reply?.connection ?? "stopped";
  const connected = connection === "connected";
  byId("dot").classList.toggle("on", connected);
  byId("status-word").textContent = connected
    ? `Connected to Moltrex ${reply?.appVersion ?? ""}`.trim()
    : connection === "stopped" ? "Moltrex isn’t running" : "Moltrex isn’t installed";
  byId("banner-saved").hidden = !connected;
  byId("banner-stopped").hidden = connection !== "stopped";
  byId("banner-missing").hidden = connection !== "missing";
  form.disabled = !connected;
  showProblem(reply?.problem?.message ?? null);
  byId("footer").textContent = connected
    ? `Moltrex extension ${version} · changes save as you make them, in Moltrex’s settings`
    : `Moltrex extension ${version}`;
  if (reply) drawRules(reply.rules);
}

/** The controls from the rules. A box the user is typing in keeps what they typed. */
function drawRules(rules: Rules): void {
  for (const radio of document.querySelectorAll<HTMLInputElement>('input[name="when"]')) {
    radio.checked = radio.value === rules.when;
  }
  if (document.activeElement !== minSize) {
    minSize.value = megabytes(rules.min_size);
    minSize.removeAttribute("aria-invalid");
  }

  byId("types").replaceChildren(...rules.skip_types.map((type) =>
    el("li", { className: "chip" }, `.${type}`,
      iconButton(`Remove .${type}`, "M3 3l6 6M9 3l-6 6", "0 0 12 12", "", () =>
        void change({ skip_types: rules.skip_types.filter((t) => t !== type) })))));

  byId("no-sites").hidden = rules.sites.length > 0;
  byId("site-list").replaceChildren(...[...rules.sites]
    .sort((a, b) => a.site.localeCompare(b.site))
    .map((rule) => {
      const select = el("select", { attrs: { "aria-label": `Downloads from ${rule.site}` } },
        el("option", { text: "Always Moltrex", attrs: { value: "always" } }),
        el("option", { text: "Never Moltrex", attrs: { value: "never" } }));
      select.value = rule.mode;
      select.addEventListener("change", () => void change({
        sites: rules.sites.map((r) => (r.site === rule.site ? { site: r.site, mode: select.value } : r)),
      }));
      return el("li", { className: "site-row" },
        el("span", { className: "site-name", text: rule.site }),
        select,
        iconButton(`Forget ${rule.site}`, "M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.7 8.5h5.6l.7-8.5", "0 0 16 16", "large",
          () => void change({ sites: rules.sites.filter((r) => r.site !== rule.site) })));
    }));

  bypass.value = rules.bypass_key;
  setSwitch(byId("context-menu"), rules.context_menu);
  setSwitch(byId("private-windows"), rules.private_windows);
  void drawPrivateLine(rules.private_windows);
}

/** Private windows need the browser's own permission too, or the extension never sees them. */
async function drawPrivateLine(on: boolean): Promise<void> {
  const line = byId("private-line");
  if (!on) {
    line.textContent = "Off: they stay in the browser, so Moltrex never sees a private window’s files or cookies.";
    return;
  }
  const allowed = await chrome.extension.isAllowedIncognitoAccess();
  line.textContent = allowed
    ? "On: Moltrex gets them, and keeps them in its list like any other download."
    : "On, but your browser doesn’t let this extension into private windows yet. Allow it in the browser’s settings for Moltrex’s extension.";
}

function iconButton(label: string, path: string, viewBox: string, size: string, onClick: () => void): HTMLButtonElement {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", viewBox);
  svg.setAttribute("width", size === "large" ? "14" : "10");
  svg.setAttribute("height", size === "large" ? "14" : "10");
  svg.setAttribute("aria-hidden", "true");
  const shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
  shape.setAttribute("d", path);
  svg.append(shape);
  const button = el("button", { className: `icon-button ${size}`.trim(), attrs: { type: "button", "aria-label": label } }, svg);
  button.addEventListener("click", onClick);
  return button;
}

function showProblem(message: string | null): void {
  const problem = byId("problem");
  problem.hidden = message === null;
  problem.textContent = message ?? "";
}

async function change(changes: RuleChanges): Promise<void> {
  draw(await ask({ moltrex: "change", changes }));
}

async function refresh(): Promise<void> {
  draw(await ask({ moltrex: "look" }));
}

// --- the controls ------------------------------------------------------------------------------

for (const radio of document.querySelectorAll<HTMLInputElement>('input[name="when"]')) {
  radio.addEventListener("change", () => void change({ when: radio.value }));
}

minSize.addEventListener("change", () => {
  const bytes = bytesFromMegabytes(minSize.value);
  if (bytes === null) {
    minSize.setAttribute("aria-invalid", "true");
    showProblem("Type a size in MB, like 1 or 0.5. 0 sends every file to Moltrex.");
    return;
  }
  minSize.removeAttribute("aria-invalid");
  minSize.blur(); // let the saved value draw back in, as Moltrex rounds it to whole KB
  void change({ min_size: bytes });
});

byId<HTMLFormElement>("add-type").addEventListener("submit", (event) => {
  event.preventDefault();
  const type = cleanType(newType.value);
  if (!last || !type) {
    showProblem(newType.value.trim() ? `“${newType.value.trim()}” isn’t a file type, like pdf or zip.` : null);
    return;
  }
  newType.value = "";
  if (!last.rules.skip_types.includes(type)) void change({ skip_types: [...last.rules.skip_types, type] });
});

byId<HTMLFormElement>("add-site").addEventListener("submit", (event) => {
  event.preventDefault();
  const site = cleanSite(newSite.value);
  if (!last || !site) {
    showProblem(newSite.value.trim() ? `“${newSite.value.trim()}” isn’t a website’s name, like example.org.` : null);
    return;
  }
  newSite.value = "";
  const others = last.rules.sites.filter((rule) => rule.site !== site);
  void change({ sites: [...others, { site, mode: "always" }] });
});

bypass.addEventListener("change", () => void change({ bypass_key: bypass.value }));
byId("context-menu").addEventListener("click", () => {
  if (last) void change({ context_menu: !last.rules.context_menu });
});
byId("private-windows").addEventListener("click", () => {
  if (last) void change({ private_windows: !last.rules.private_windows });
});

byId("start").addEventListener("click", async (event) => {
  const button = event.currentTarget as HTMLButtonElement;
  button.disabled = true;
  button.textContent = "Starting Moltrex…";
  const reply = await ask({ moltrex: "start" });
  button.disabled = false;
  button.textContent = "Start Moltrex";
  draw(reply);
});

byId<HTMLAnchorElement>("install").href = chrome.runtime.getManifest().homepage_url ?? "https://github.com/DarkCodeGD/moltrex";

// The app pushed new rules (another browser, Settings → Browser, "Do the same for this site").
chrome.storage.onChanged.addListener((changes, area) => {
  const rules = area === "local" ? asRules(changes.rules?.newValue) : null;
  if (rules !== null && last !== null && rules.rev !== last.rules.rev) draw({ ...last, rules });
});

window.addEventListener("focus", () => void refresh());

// The section list follows the reading position.
const links = new Map([...document.querySelectorAll<HTMLAnchorElement>(".nav a")].map((a) => [a.hash.slice(1), a]));
const observer = new IntersectionObserver((entries) => {
  const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
  const id = visible[0]?.target.id;
  if (!id) return;
  for (const [key, link] of links) link.classList.toggle("current", key === id);
}, { rootMargin: "0px 0px -60% 0px" });
for (const id of links.keys()) observer.observe(byId(id));

void refresh();
