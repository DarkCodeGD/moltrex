// SPDX-License-Identifier: GPL-3.0-or-later
// The bridge (docs/PROTOCOL.md "A session"): hello first, replies matched by id in any order,
// events and app requests routed, every pending request settled when the line drops, and the
// port closed after five quiet minutes but never while something is pending.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Bridge, BridgeError, IDLE_MS, type Answer, type NativePort } from "../src/bridge";
import { HOST, type Envelope } from "../src/protocol";

const RULES = { rev: 3, when: "ask" };
const WELCOME = { v: 1, type: "welcome", protocol: 1, app_version: "9.9", features: ["status"], rules: RULES };

/** The browser's side of one native port. */
class FakePort implements NativePort {
  sent: Envelope[] = [];
  disconnected = false;
  private messageListeners: ((m: unknown) => void)[] = [];
  private disconnectListeners: ((p: NativePort & { error?: { message?: string } | null }) => void)[] = [];
  error: { message?: string } | null = null;

  postMessage(message: object): void {
    if (this.disconnected) throw new Error("Attempt to postMessage on disconnected port");
    this.sent.push(structuredClone(message) as Envelope);
  }
  disconnect(): void {
    this.disconnected = true; // the browser fires no onDisconnect for our own disconnect()
  }
  onMessage = { addListener: (f: (m: unknown) => void) => void this.messageListeners.push(f) };
  onDisconnect = {
    addListener: (f: (p: NativePort & { error?: { message?: string } | null }) => void) =>
      void this.disconnectListeners.push(f),
  };

  /** The app (through the host) says something. */
  receive(message: unknown): void {
    for (const f of this.messageListeners) f(message);
  }
  /** The host exits: the browser closes the port. */
  drop(error?: string): void {
    this.disconnected = true;
    this.error = error === undefined ? null : { message: error };
    for (const f of this.disconnectListeners) f(this);
  }
  last(): Envelope {
    const message = this.sent.at(-1);
    if (message === undefined) throw new Error("nothing sent");
    return message;
  }
}

interface Harness {
  bridge: Bridge;
  ports: FakePort[];
  events: Envelope[];
  closes: string[];
  port(): FakePort;
}

function harness(extra: { onRequest?: (m: Envelope) => Promise<Answer>; lastError?: () => string | undefined; idleMs?: number | null } = {}): Harness {
  const ports: FakePort[] = [];
  const events: Envelope[] = [];
  const closes: string[] = [];
  const bridge = new Bridge({
    connect: (host) => {
      expect(host).toBe(HOST);
      const port = new FakePort();
      ports.push(port);
      return port;
    },
    browser: "firefox",
    version: "0.1.0",
    onEvent: (m) => events.push(m),
    onClose: (why) => closes.push(why),
    ...extra,
  });
  return {
    bridge, ports, events, closes,
    port: () => {
      const port = ports.at(-1);
      if (port === undefined) throw new Error("no port opened");
      return port;
    },
  };
}

/** Let the bridge's awaits run. */
const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

async function opened(h: Harness, start = false): Promise<FakePort> {
  const welcome = h.bridge.open({ start });
  const port = h.port();
  port.receive({ ...WELCOME, re: port.sent[0]?.id });
  await welcome;
  return port;
}

describe("opening a session", () => {
  it("connects only when asked, and says hello first", async () => {
    const h = harness();
    expect(h.ports).toHaveLength(0);
    const welcome = h.bridge.open({ start: true });
    expect(h.port().sent).toEqual([{
      v: 1, type: "hello", id: 1, accepts: [1], client: "moltrex-extension",
      client_version: "0.1.0", browser: "firefox", features: ["open_page"], start: true,
    }]);
    h.port().receive({ ...WELCOME, re: 1 });
    await expect(welcome).resolves.toEqual({ protocol: 1, app_version: "9.9", features: ["status"], rules: RULES });
    expect(h.bridge.connected).toBe(true);
  });

  it("holds requests until the welcome, then sends them in order", async () => {
    const h = harness();
    const first = h.bridge.request("get_status");
    const second = h.bridge.request("get_rules");
    await settle();
    expect(h.port().sent.map((m) => m.type)).toEqual(["hello"]);
    h.port().receive({ ...WELCOME, re: 1 });
    await settle();
    expect(h.port().sent.map((m) => [m.type, m.id])).toEqual([["hello", 1], ["get_status", 2], ["get_rules", 3]]);
    h.port().receive({ v: 1, type: "rules", re: 3, rules: RULES });
    h.port().receive({ v: 1, type: "status", re: 2, speed: 0 });
    await expect(first).resolves.toMatchObject({ type: "status" });
    await expect(second).resolves.toMatchObject({ type: "rules" });
    expect(h.ports).toHaveLength(1);
  });

  it("reports Moltrex not running, closes, and dials again next time", async () => {
    const h = harness();
    const status = h.bridge.request("get_status");
    h.port().receive({ v: 1, type: "error", re: 1, code: "not_running", message: "Moltrex isn't running." });
    await expect(status).rejects.toMatchObject({ code: "not_running", message: "Moltrex isn't running." });
    expect(h.port().disconnected).toBe(true);
    expect(h.bridge.connected).toBe(false);
    await opened(h, true);
    expect(h.ports).toHaveLength(2);
    expect(h.port().sent[0]).toMatchObject({ type: "hello", id: 1, start: true }); // ids restart per connection
  });

  it("hears nothing but the welcome before the welcome", async () => {
    const h = harness();
    const welcome = h.bridge.open();
    h.port().receive({ v: 1, type: "rules", rules: RULES });
    h.port().receive({ v: 1, type: "open_page", id: 5, url: "https://a.test/" });
    h.port().receive({ ...WELCOME, re: 1 });
    await welcome;
    await settle();
    expect(h.events).toEqual([]);
    expect(h.port().sent.map((m) => m.type)).toEqual(["hello"]);
  });

  it("turns away a welcome for a protocol it doesn't speak", async () => {
    const h = harness();
    const welcome = h.bridge.open();
    h.port().receive({ ...WELCOME, re: 1, protocol: 2 });
    await expect(welcome).rejects.toMatchObject({ code: "version" });
    expect(h.port().disconnected).toBe(true);
  });

  it("passes the app's version error through, with its advice", async () => {
    const h = harness();
    const welcome = h.bridge.open();
    h.port().receive({
      v: 1, type: "error", re: 1, code: "version", accepts: [1],
      message: "This Moltrex speaks protocol version 1; the extension needs 2. Update Moltrex.",
    });
    await expect(welcome).rejects.toThrow(/Update Moltrex\./);
  });
});

describe("in a session", () => {
  it("matches replies that come back out of order", async () => {
    const h = harness();
    const port = await opened(h);
    const caught = h.bridge.request("catch", { download: { url: "https://a.test/f.iso" } });
    const status = h.bridge.request("get_status");
    await settle();
    const [catchId, statusId] = port.sent.slice(1).map((m) => m.id);
    port.receive({ v: 1, type: "status", re: statusId, speed: 1 });
    await expect(status).resolves.toMatchObject({ speed: 1 });
    port.receive({ v: 1, type: "caught", re: catchId, decision: "moltrex" });
    await expect(caught).resolves.toMatchObject({ decision: "moltrex" });
  });

  it("rejects with the app's error code, and an unknown code counts as failed", async () => {
    const h = harness();
    const port = await opened(h);
    const bad = h.bridge.request("add", { urls: [] });
    const odd = h.bridge.request("get_status");
    await settle();
    port.receive({ v: 1, type: "error", re: 2, code: "invalid", message: "No links.", field: "urls" });
    port.receive({ v: 1, type: "error", re: 3, code: "exploded" });
    await expect(bad).rejects.toMatchObject({ code: "invalid", message: "No links." });
    await expect(odd).rejects.toMatchObject({ code: "failed" });
    const error = await bad.catch((e: unknown) => e);
    expect(error).toBeInstanceOf(BridgeError);
    expect((error as BridgeError).reply?.field).toBe("urls");
  });

  it("hands events to onEvent, and ignores junk and strays", async () => {
    const h = harness();
    const port = await opened(h);
    port.receive({ v: 1, type: "rules", rules: { ...RULES, rev: 4 } });
    for (const junk of [null, "rules", [1], { type: "rules" }, { v: 1, type: "x", id: 0 }, { v: 1, type: "x", re: 1.5 }]) {
      port.receive(junk);
    }
    port.receive({ v: 1, type: "status", re: 99 }); // nobody asked
    expect(h.events).toEqual([{ v: 1, type: "rules", rules: { ...RULES, rev: 4 } }]);
    expect(h.bridge.connected).toBe(true);
  });

  it("answers the app's requests, one reply each, unsupported when nobody handles them", async () => {
    const h = harness();
    const port = await opened(h);
    port.receive({ v: 1, type: "open_page", id: 7, url: "https://a.test/" });
    await settle();
    expect(port.last()).toEqual({
      v: 1, type: "error", re: 7, code: "unsupported", message: "The extension doesn't take open_page.",
    });
  });

  it("sends a handler's answer, or failed if it throws", async () => {
    const h = harness({
      onRequest: async (m) => {
        if (m.url === "boom") throw new Error("no tab");
        return { type: "page_opened", fields: { ok: true } };
      },
    });
    const port = await opened(h);
    port.receive({ v: 1, type: "open_page", id: 7, url: "https://a.test/" });
    port.receive({ v: 1, type: "open_page", id: 8, url: "boom" });
    await settle();
    expect(port.sent.slice(-2)).toEqual([
      { v: 1, type: "page_opened", re: 7, ok: true },
      { v: 1, type: "error", re: 8, code: "failed", message: "no tab" },
    ]);
  });

  it("sends events only on an open session", async () => {
    const h = harness();
    expect(h.bridge.notify("withdraw", { catch: 2 })).toBe(false);
    expect(h.ports).toHaveLength(0); // an event never opens a line
    const port = await opened(h);
    expect(h.bridge.notify("withdraw", { catch: 2 })).toBe(true);
    expect(port.last()).toEqual({ v: 1, type: "withdraw", catch: 2 });
  });
});

describe("when the line drops", () => {
  it("fails every pending request with the browser's reason, then dials again", async () => {
    const h = harness();
    const port = await opened(h);
    const caught = h.bridge.request("catch", { download: { url: "https://a.test/f.iso" } });
    const status = h.bridge.request("get_status");
    await settle();
    port.drop("Native application tried to send a message of 1048577 bytes");
    for (const pending of [caught, status]) {
      await expect(pending).rejects.toMatchObject({ code: "unreachable", message: /1048577/ });
    }
    expect(h.closes).toEqual(["Native application tried to send a message of 1048577 bytes"]);
    await opened(h);
    expect(h.ports).toHaveLength(2);
  });

  it("reads Chrome's lastError when the port carries no error", async () => {
    const h = harness({ lastError: () => "Specified native messaging host not found." });
    const welcome = h.bridge.open();
    h.port().drop();
    await expect(welcome).rejects.toMatchObject({ code: "unreachable", message: "Specified native messaging host not found." });
  });

  it("treats a port that throws on send as dropped", async () => {
    const h = harness();
    const port = await opened(h);
    port.disconnected = true; // gone, and the browser hasn't said so yet
    await expect(h.bridge.request("get_status")).rejects.toMatchObject({ code: "unreachable" });
    expect(h.bridge.connected).toBe(false);
  });

  it("ignores what a dropped session's port still delivers", async () => {
    const h = harness();
    const old = await opened(h);
    old.drop();
    await opened(h);
    old.receive({ v: 1, type: "rules", rules: RULES });
    expect(h.events).toEqual([]);
  });
});

describe("quiet time", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("closes the port after five quiet minutes", async () => {
    const h = harness();
    const port = await opened(h);
    vi.advanceTimersByTime(IDLE_MS - 1);
    expect(port.disconnected).toBe(false);
    vi.advanceTimersByTime(1);
    expect(port.disconnected).toBe(true);
    expect(h.closes).toEqual(["Nothing to say for five minutes."]);
  });

  it("never closes while a question is waiting, however long it takes", async () => {
    const h = harness();
    const port = await opened(h);
    const caught = h.bridge.request("catch", { download: { url: "https://a.test/f.iso" } });
    await vi.advanceTimersByTimeAsync(3 * IDLE_MS);
    expect(port.disconnected).toBe(false);
    port.receive({ v: 1, type: "caught", re: 2, decision: "browser", reason: "user" });
    await caught;
    vi.advanceTimersByTime(IDLE_MS);
    expect(port.disconnected).toBe(true);
  });

  it("with no quiet limit, stays open as long as Moltrex does (D72)", async () => {
    const h = harness({ idleMs: null });
    const port = await opened(h);
    vi.advanceTimersByTime(24 * 60 * 60 * 1000);
    expect(port.disconnected).toBe(false);
    port.receive({ v: 1, type: "rules", rules: RULES }); // a change made in Moltrex's window
    expect(h.events.map((e) => e.type)).toEqual(["rules"]);
  });

  it("starts the five minutes again on every message", async () => {
    const h = harness();
    const port = await opened(h);
    vi.advanceTimersByTime(IDLE_MS - 1000);
    port.receive({ v: 1, type: "rules", rules: RULES });
    vi.advanceTimersByTime(IDLE_MS - 1000);
    expect(port.disconnected).toBe(false);
  });
});
