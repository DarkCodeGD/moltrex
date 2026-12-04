// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's line to Moltrex: one native-messaging port, opened when there's something to
// say and closed after five quiet minutes (docs/PROTOCOL.md "A session", D59).
//
//   request("get_status")  ─►  no port? connect, send hello, wait for welcome
//                          ─►  send {id: n, ...}, remember n
//   reply {re: n}          ─►  settle that request (in any order: a catch can take minutes)
//   event (no id, no re)   ─►  onEvent (the app pushing new rules)
//   app request {id}       ─►  onRequest, whose answer goes back with re = id
//   port closes            ─►  every pending request fails with "unreachable"; the next
//                              request dials again
//
// Nothing here touches browser globals: the port comes from `connect`, the clock from `timers`,
// so the tests drive it with fakes.

import {
  ACCEPTS, CLIENT, FEATURES, HOST, MAX_ID, VERSION,
  asEnvelope, asWelcome, errorCode,
  type Browser, type Envelope, type ErrorCode, type Welcome,
} from "./protocol";

/** The slice of `runtime.Port` the bridge uses. */
export interface NativePort {
  postMessage(message: object): void;
  disconnect(): void;
  onMessage: { addListener(listener: (message: unknown) => void): void };
  onDisconnect: { addListener(listener: (port: NativePort & { error?: { message?: string } | null }) => void): void };
}

export interface Timers {
  setTimeout(callback: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}

/** A request that didn't get its reply: the app's `error`, or the line going down. */
export class BridgeError extends Error {
  constructor(
    readonly code: ErrorCode,
    message: string,
    readonly reply: Envelope | null = null,
  ) {
    super(message);
    this.name = "BridgeError";
  }
}

/** The answer to an app's request: a reply's type and fields, or an error. */
export type Answer = { type: string; fields?: Record<string, unknown> } | BridgeError;

export interface BridgeOptions {
  connect: (host: string) => NativePort;
  browser: Browser;
  version: string;
  /** Why the browser closed the port, where it says so outside the port (Chrome's lastError). */
  lastError?: () => string | undefined;
  onEvent?: (message: Envelope) => void;
  /** A session opened: its welcome carries the app's current rules. */
  onWelcome?: (welcome: Welcome) => void;
  onRequest?: (message: Envelope) => Promise<Answer>;
  /** The session went down; the next request opens a new one. */
  onClose?: (reason: string) => void;
  /** Close a quiet session after this long; null keeps it open while Moltrex runs (D72). */
  idleMs?: number | null;
  timers?: Timers;
}

export const IDLE_MS = 5 * 60 * 1000;

interface Pending {
  resolve: (reply: Envelope) => void;
  reject: (error: BridgeError) => void;
}

/** One connection: its port, its numbering and its unanswered requests. */
interface Session {
  port: NativePort;
  nextId: number;
  pending: Map<number, Pending>;
  ready: Promise<Welcome>; // settles on the welcome (or the error that replaced it)
  welcome: Welcome | null;
  open: boolean;
}

export class Bridge {
  private session: Session | null = null;
  private idleTimer: unknown = null;
  private readonly options: BridgeOptions;
  private readonly idleMs: number | null;
  private readonly timers: Timers;

  constructor(options: BridgeOptions) {
    this.options = options;
    this.idleMs = options.idleMs === undefined ? IDLE_MS : options.idleMs;
    this.timers = options.timers ?? globalThis;
  }

  /** The welcome of the open session, if one is open. */
  get welcome(): Welcome | null {
    return this.session?.welcome ?? null;
  }

  get connected(): boolean {
    return this.session?.open === true && this.session.welcome !== null;
  }

  /** Open a session (or reuse the open one). `start` lets the host start Moltrex when it isn't
   * running: only for something the user just did that needs it (PROTOCOL.md). */
  async open({ start = false } = {}): Promise<Welcome> {
    return this.ensureSession(start).ready;
  }

  /** Send a request and wait for its reply, which may take minutes (a `catch`). An `error`
   * reply, or the session ending first, rejects with a BridgeError. `onSent` learns the
   * request's id as it goes out (a `withdraw` names its catch by it). */
  async request(
    type: string,
    fields: Record<string, unknown> = {},
    { start = false, onSent }: { start?: boolean; onSent?: (id: number) => void } = {},
  ): Promise<Envelope> {
    const session = this.ensureSession(start);
    await session.ready;
    if (!session.open) throw new BridgeError("unreachable", "Moltrex closed the connection.");
    const id = this.nextId(session);
    const reply = new Promise<Envelope>((resolve, reject) => {
      session.pending.set(id, { resolve, reject });
    });
    this.touch();
    this.post(session, { ...fields, v: VERSION, type, id });
    onSent?.(id);
    return reply;
  }

  /** Send an event: no reply comes back. Only on an open session; otherwise it's dropped, as
   * the app never queues for an extension that isn't connected, and neither does this side. */
  notify(type: string, fields: Record<string, unknown> = {}): boolean {
    const session = this.session;
    if (!session?.open || session.welcome === null) return false;
    this.post(session, { ...fields, v: VERSION, type });
    this.touch();
    return true;
  }

  /** Close the session now; pending requests fail with "unreachable". */
  close(reason = "The extension closed the connection."): void {
    const session = this.session;
    if (session === null) return;
    try {
      session.port.disconnect();
    } catch {
      // already gone
    }
    this.ended(session, reason);
  }

  private ensureSession(start: boolean): Session {
    if (this.session?.open) return this.session;
    const port = this.options.connect(HOST);
    let opened!: (welcome: Welcome) => void;
    let failed!: (error: BridgeError) => void;
    const session: Session = {
      port,
      nextId: 1,
      pending: new Map(),
      ready: new Promise<Welcome>((resolve, reject) => {
        opened = resolve;
        failed = reject;
      }),
      welcome: null,
      open: true,
    };
    session.ready.catch(() => undefined); // a failed hello also rejects the request awaiting it
    this.session = session;
    port.onMessage.addListener((message) => this.received(session, message));
    port.onDisconnect.addListener((p) => {
      const why = p.error?.message ?? this.options.lastError?.() ?? "Moltrex closed the connection.";
      this.ended(session, why);
    });
    const helloId = this.nextId(session);
    session.pending.set(helloId, {
      resolve: (reply) => {
        const welcome = asWelcome(reply);
        if (welcome === null) {
          const error = new BridgeError("version", "Moltrex answered in a way this extension doesn't understand. Update the extension.", reply);
          failed(error);
          this.close(error.message);
          return;
        }
        session.welcome = welcome;
        opened(welcome);
        this.options.onWelcome?.(welcome);
        this.touch();
      },
      reject: (error) => {
        failed(error);
        this.close(error.message);
      },
    });
    this.post(session, {
      v: VERSION, type: "hello", id: helloId, accepts: ACCEPTS, client: CLIENT,
      client_version: this.options.version, browser: this.options.browser,
      features: FEATURES, start,
    });
    return session;
  }

  private received(session: Session, raw: unknown): void {
    if (session !== this.session || !session.open) return;
    const message = asEnvelope(raw);
    if (message === null) return; // the host only relays well-formed frames; ignore the rest
    this.touch();
    if (message.re !== undefined) {
      const waiting = session.pending.get(message.re);
      if (waiting === undefined) return; // a reply nobody's waiting for (late, or a stray)
      session.pending.delete(message.re);
      if (message.type === "error") {
        const text = typeof message.message === "string" ? message.message : "Moltrex refused the request.";
        waiting.reject(new BridgeError(errorCode(message), text, message));
      } else {
        waiting.resolve(message);
      }
      this.touch();
    } else if (session.welcome === null) {
      // nothing but the welcome is expected before the welcome
    } else if (message.id !== undefined) {
      void this.answer(session, message.id, message);
    } else {
      this.options.onEvent?.(message);
    }
  }

  /** An app's request: always exactly one reply, even when nobody here handles it. */
  private async answer(session: Session, re: number, request: Envelope): Promise<void> {
    let answer: Answer;
    try {
      answer = this.options.onRequest
        ? await this.options.onRequest(request)
        : new BridgeError("unsupported", `The extension doesn't take ${request.type}.`);
    } catch (error) {
      answer = new BridgeError("failed", error instanceof Error ? error.message : String(error));
    }
    if (!session.open) return;
    const reply = answer instanceof BridgeError
      ? { v: VERSION, type: "error", re, code: answer.code, message: answer.message }
      : { ...answer.fields, v: VERSION, type: answer.type, re };
    this.post(session, reply);
    this.touch();
  }

  private ended(session: Session, reason: string): void {
    if (!session.open) return;
    session.open = false;
    if (this.session === session) {
      this.session = null;
      this.stopIdle();
    }
    const pending = [...session.pending.values()];
    session.pending.clear();
    for (const waiting of pending) waiting.reject(new BridgeError("unreachable", reason));
    this.options.onClose?.(reason);
  }

  private post(session: Session, message: Envelope): void {
    try {
      session.port.postMessage(message);
    } catch (error) {
      this.ended(session, error instanceof Error ? error.message : String(error));
    }
  }

  private nextId(session: Session): number {
    const id = session.nextId;
    session.nextId = id >= MAX_ID ? 1 : id + 1; // never reached in practice, but never unsafe
    return id;
  }

  /** Something happened: restart the quiet-time clock, unless something is still pending
   * (then the session stays open however long the user takes to answer). */
  private touch(): void {
    this.stopIdle();
    const session = this.session;
    if (session === null || session.pending.size > 0 || this.idleMs === null) return;
    this.idleTimer = this.timers.setTimeout(() => {
      this.idleTimer = null;
      if (this.session === session) {
        this.close("Nothing to say for five minutes.");
      }
    }, this.idleMs);
  }

  private stopIdle(): void {
    if (this.idleTimer !== null) {
      this.timers.clearTimeout(this.idleTimer);
      this.idleTimer = null;
    }
  }
}
