// SPDX-License-Identifier: GPL-3.0-or-later
// The little the pages need from the DOM, and their one way to the background. Elements are
// built with properties and text nodes, never innerHTML, so nothing from the app or a web page
// is ever parsed as markup.

import type { PageReply, PageRequest } from "./service";

type Props = {
  className?: string;
  text?: string;
  attrs?: Record<string, string>;
};

/** A new element: `el("li", {className: "row"}, child, "text")`. */
export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Props = {},
  ...children: (Node | string)[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props.className) node.className = props.className;
  if (props.text !== undefined) node.textContent = props.text;
  for (const [name, value] of Object.entries(props.attrs ?? {})) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** The page's element with this id; a missing one is the page's own bug, so it throws. */
export function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (node === null) throw new Error(`#${id} is missing from the page`);
  return node as T;
}

/** Ask the background (pages/service.ts). The background always answers; if the call itself
 * fails (the background was being restarted), it reads as "not running" with the reason. */
export async function ask(request: PageRequest): Promise<PageReply | null> {
  try {
    return (await chrome.runtime.sendMessage(request)) as PageReply;
  } catch (error) {
    console.warn("Moltrex: the background didn't answer", error);
    return null;
  }
}

/** A switch (`role="switch"`) shows `on`. */
export function setSwitch(button: HTMLElement, on: boolean): void {
  button.setAttribute("aria-checked", String(on));
}
