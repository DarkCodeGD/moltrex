// SPDX-License-Identifier: GPL-3.0-or-later
// When the browser downloads something itself that Moltrex should have had, the extension says
// why, once (D71).
//
//   the catcher, the right-click menu ── a Why ──► Notices.tell
//        first time this browser session, for this reason? ── no ──► nothing (still logged)
//                                    │ yes
//                                    ▼
//        the toolbar icon gets an orange "!", its tooltip the reason
//        the popup shows the reason at its top, then clears the "!" (Notices.take)
//
// No desktop notification: that needs the `notifications` permission, which Chrome warns about
// at install and re-asks for on update. "Once" is per reason and per browser session: with
// Moltrex missing, thirty downloads would otherwise mean thirty "!"s for one cause.

import { connectionOf } from "./pages/model";

/** Why the browser kept a download Moltrex was meant to have. */
export type Why =
  | { kind: "bridge"; code: string; message: string } // Moltrex couldn't be reached
  | { kind: "failed" } // Moltrex answered, but something went wrong in it
  | { kind: "refused"; message: string | null } // Moltrex turned a link down, in its words
  | { kind: "private" } // a private window's link, while Moltrex leaves those alone
  | { kind: "old_app" }; // a Moltrex without `add`

export interface Notice {
  /** What "once" counts by: the same key isn't told twice in a browser session. */
  key: string;
  text: string;
}

const KEPT = "The browser downloaded a file itself:";

export function noticeFor(why: Why): Notice {
  switch (why.kind) {
    case "bridge":
      if (why.code === "version") {
        return { key: "version", text: `${KEPT} this extension and Moltrex are too far apart in version. Update the older one.` };
      }
      return connectionOf(why.code, why.message) === "missing"
        ? { key: "missing", text: `${KEPT} it can’t find the Moltrex app on this computer.` }
        : { key: "stopped", text: `${KEPT} Moltrex didn’t start.` };
    case "failed":
      return { key: "failed", text: `${KEPT} something went wrong in Moltrex. Its log says what.` };
    case "refused":
      return why.message
        ? { key: `refused:${why.message}`, text: `${KEPT} Moltrex said “${why.message}”` }
        : { key: "refused", text: `${KEPT} Moltrex couldn’t take the link.` };
    case "private":
      return {
        key: "private",
        text: `${KEPT} it came from a private window, and Moltrex leaves those to the browser. Rules… can change that.`,
      };
    case "old_app":
      return { key: "old_app", text: `${KEPT} this Moltrex is too old for “Download link with Moltrex”. Update Moltrex.` };
  }
}

export interface NoticeDeps {
  /** Session storage: the notice waiting for the popup, and the keys told this session. */
  store: {
    get(): Promise<{ notice: Notice | null; told: string[] }>;
    set(state: { notice: Notice | null; told: string[] }): Promise<void>;
  };
  /** The toolbar icon: an "!" and the reason as its tooltip, or back to plain (null). */
  badge(notice: Notice | null): Promise<void>;
}

export class Notices {
  constructor(private readonly deps: NoticeDeps) {}

  /** Say why, unless this reason was said already this session. True if it was said now. */
  async tell(why: Why): Promise<boolean> {
    const notice = noticeFor(why);
    const { told } = await this.deps.store.get();
    if (told.includes(notice.key)) return false;
    await this.deps.store.set({ notice, told: [...told, notice.key] });
    await this.deps.badge(notice);
    return true;
  }

  /** For the popup: the notice to show, if any, now that the user has seen it. */
  async take(): Promise<Notice | null> {
    const { notice, told } = await this.deps.store.get();
    if (notice === null) return null;
    await this.deps.store.set({ notice: null, told });
    await this.deps.badge(null);
    return notice;
  }
}

/** The real browser's half: session storage and the toolbar icon. */
export function browserNotices(): Notices {
  return new Notices({
    store: {
      async get() {
        const stored = await chrome.storage.session.get(["notice", "noticesTold"]);
        const notice = stored.notice as Partial<Notice> | null | undefined;
        const noticesTold: unknown = stored.noticesTold;
        const valid = typeof notice?.key === "string" && typeof notice.text === "string";
        return {
          notice: valid ? (notice as Notice) : null,
          told: Array.isArray(noticesTold) ? noticesTold.filter((k): k is string => typeof k === "string") : [],
        };
      },
      async set({ notice, told }) {
        await chrome.storage.session.set({ notice, noticesTold: told });
      },
    },
    async badge(notice) {
      await chrome.action.setBadgeText({ text: notice === null ? "" : "!" });
      if (notice !== null) await chrome.action.setBadgeBackgroundColor({ color: "#f26b1d" });
      await chrome.action.setTitle({ title: notice === null ? "Moltrex" : `Moltrex: ${notice.text}` });
    },
  });
}
