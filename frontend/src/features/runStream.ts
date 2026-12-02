import type { components } from "../api/generated/schema";

export type RunEvent = components["schemas"]["RunEvent"];
type RunEventType = components["schemas"]["RunEventType"];

/** Exhaustive over the contract's RunEventType: a new type in the contract is a type error here. */
const EVENT_TYPES: Record<RunEventType, true> = {
  "run.created": true, "run.status_changed": true, "plan.revised": true, "proposal.received": true,
  "proposal.rejected": true, "clarification.requested": true, "action.status_changed": true,
  "approval.requested": true, "approval.decided": true, "approval.invalidated": true, "attempt.started": true,
  "attempt.finished": true, "receipt.recorded": true, "command.accepted": true, "command.delivered": true,
  "command.applied": true, "command.rejected": true, "reconciliation.required": true,
  "reconciliation.resolved": true, "budget.updated": true, "context.built": true,
  "connector.health_changed": true, "activation.changed": true, "activation.invalidated": true,
};
const TYPE_LIST = Object.keys(EVENT_TYPES) as RunEventType[];

export const MAX_BUFFERED_EVENTS = 500;

/** Reducer state for one run's stream (API-S-05). The stream is a cache of run_events, not authority. */
export interface StreamData {
  lastSequence: number;
  events: RunEvent[];
  lastEventAt: string | null;
}

export type ApplyResult = { kind: "applied"; state: StreamData } | { kind: "ignored"; state: StreamData } | { kind: "gap"; state: StreamData };

/** Applies only the next contiguous sequence. Duplicates and older events are ignored. A skipped sequence is a gap. */
export function applyEvent(state: StreamData, event: RunEvent): ApplyResult {
  if (event.sequence <= state.lastSequence) return { kind: "ignored", state };
  if (event.sequence !== state.lastSequence + 1) return { kind: "gap", state };
  const events = [...state.events, event].slice(-MAX_BUFFERED_EVENTS);
  return { kind: "applied", state: { lastSequence: event.sequence, events, lastEventAt: event.occurred_at } };
}

export const initialStreamData = (lastSequence: number): StreamData => ({ lastSequence, events: [], lastEventAt: null });

export type StreamStatus = "connecting" | "live" | "reconnecting" | "resnapshotting" | "stopped";
export type StopReason = "AUTH_EXPIRED" | "PERMISSION_REVOKED" | "SESSION_REVOKED" | "UNAUTHORIZED" | "NOT_FOUND" | "UNKNOWN";

/** The subset of the EventSource interface the stream uses. */
export interface EventSourceLike {
  readyState: number;
  onopen: ((e: Event) => void) | null;
  onerror: ((e: Event) => void) | null;
  addEventListener(type: string, listener: (e: MessageEvent<string>) => void): void;
  close(): void;
}
export const ES_CONNECTING = 0;
export const ES_CLOSED = 2;

export interface RunStreamOptions {
  runId: string;
  /** Sequence of the snapshot the stream resumes from. */
  after: number;
  createSource: (url: string) => EventSourceLike;
  /** Fetches a fresh snapshot (GET /v1/runs/{id}). Resolves with its last_event_sequence, or rejects with its HTTP status. */
  resnapshot: () => Promise<number>;
  onEvent: (event: RunEvent) => void;
  /** The stream skipped to a new snapshot sequence. Earlier events are not replayed; the UI must say so. */
  onJump: (sequence: number) => void;
  onStatus: (status: StreamStatus, stop?: StopReason) => void;
  /** Random source in [0,1). Injectable for tests. */
  random?: () => number;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (t: unknown) => void;
}

export const BACKOFF_BASE_MS = 1000;
export const BACKOFF_MAX_MS = 30_000;

/** Exponential backoff with full jitter (UI-45). */
export function backoffMs(attempt: number, random: () => number): number {
  return Math.floor(random() * Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** attempt));
}

export const streamUrl = (runId: string, after: number): string => `/v1/runs/${encodeURIComponent(runId)}/events?after=${after}`;

function parseEvent(raw: string, runId: string): RunEvent | null {
  try {
    const v: unknown = JSON.parse(raw);
    if (!v || typeof v !== "object") return null;
    const e = v as Partial<RunEvent>;
    if (e.run_id !== runId || typeof e.sequence !== "number" || !Number.isInteger(e.sequence) || typeof e.type !== "string") return null;
    if (typeof e.occurred_at !== "string" || typeof e.event_id !== "string") return null;
    return e as RunEvent;
  } catch {
    return null;
  }
}

/**
 * One SSE connection per run with replay. While the browser retries on its own (readyState CONNECTING) it sends
 * Last-Event-ID. When the browser gives up (an HTTP error such as 410, 409 or 429, or a server close) the stream
 * takes a new snapshot, which also reveals auth and not-found answers, and reopens from its sequence with
 * backoff and jitter. A skipped sequence also takes a new snapshot.
 */
export class RunStream {
  private source: EventSourceLike | null = null;
  private last: number;
  private attempt = 0;
  private failedOpens = 0;
  private timer: unknown = null;
  private stopped = false;
  private readonly random: () => number;
  private readonly setTimer: (fn: () => void, ms: number) => unknown;
  private readonly clearTimer: (t: unknown) => void;

  constructor(private readonly o: RunStreamOptions) {
    this.last = o.after;
    this.random = o.random ?? Math.random;
    this.setTimer = o.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
    this.clearTimer = o.clearTimer ?? ((t) => clearTimeout(t as ReturnType<typeof setTimeout>));
  }

  start(): void {
    this.open();
  }

  stop(): void {
    this.stopped = true;
    this.closeSource();
    if (this.timer !== null) this.clearTimer(this.timer);
    this.timer = null;
  }

  get lastSequence(): number {
    return this.last;
  }

  private closeSource() {
    if (this.source) {
      this.source.onopen = null;
      this.source.onerror = null;
      this.source.close();
    }
    this.source = null;
  }

  private open() {
    if (this.stopped) return;
    this.o.onStatus(this.attempt === 0 ? "connecting" : "reconnecting");
    const src = this.o.createSource(streamUrl(this.o.runId, this.last));
    this.source = src;
    src.onopen = () => {
      this.attempt = 0;
      this.failedOpens = 0;
      this.o.onStatus("live");
    };
    src.onerror = () => {
      if (this.source !== src) return;
      if (src.readyState === ES_CONNECTING) {
        this.o.onStatus("reconnecting"); // the browser retries and sends Last-Event-ID
        return;
      }
      this.closeSource();
      // The browser gave up on an HTTP error. A second failure in a row means the cursor itself is unusable.
      this.failedOpens += 1;
      this.schedule(this.failedOpens >= 2);
    };
    for (const type of TYPE_LIST) src.addEventListener(type, (m) => this.onMessage(src, m));
    src.addEventListener("stream.snapshot_required", () => this.guard(src, () => { this.closeSource(); this.schedule(true); }));
    src.addEventListener("stream.closing", (m) => this.guard(src, () => this.onClosing(m.data)));
  }

  private guard(src: EventSourceLike, fn: () => void) {
    if (this.source === src && !this.stopped) fn();
  }

  private onMessage(src: EventSourceLike, m: MessageEvent<string>) {
    this.guard(src, () => {
      const event = parseEvent(m.data, this.o.runId);
      if (!event) return;
      if (event.sequence <= this.last) return; // duplicate or out of order
      if (event.sequence !== this.last + 1) {
        this.closeSource();
        this.schedule(true); // gap: take a snapshot
        return;
      }
      this.last = event.sequence;
      this.o.onEvent(event);
    });
  }

  private onClosing(raw: string) {
    let reason = "";
    try {
      const v: unknown = JSON.parse(raw);
      if (v && typeof v === "object" && "reason" in v && typeof v.reason === "string") reason = v.reason;
    } catch {
      /* an unreadable reason is treated as unknown */
    }
    this.closeSource();
    if (reason === "AUTH_EXPIRED" || reason === "PERMISSION_REVOKED" || reason === "SESSION_REVOKED") {
      this.finish(reason);
      return;
    }
    // SLOW_CLIENT, SHUTDOWN and unknown reasons: reconnect from the last applied sequence.
    this.schedule(false);
  }

  private finish(reason: StopReason) {
    this.stopped = true;
    this.o.onStatus("stopped", reason);
  }

  private schedule(jump: boolean) {
    if (this.stopped) return;
    this.o.onStatus(jump ? "resnapshotting" : "reconnecting");
    const delay = backoffMs(this.attempt, this.random);
    this.attempt += 1;
    this.timer = this.setTimer(() => void this.reconnect(jump), delay);
  }

  /** Always takes a snapshot first: its answer tells auth and not-found apart from a transient failure. */
  private async reconnect(jump: boolean) {
    this.timer = null;
    if (this.stopped) return;
    let seq: number;
    try {
      seq = await this.o.resnapshot();
    } catch (e) {
      if (this.stopped) return;
      const status = typeof e === "object" && e && "status" in e ? (e as { status: number | null }).status : null;
      if (status === 401) return this.finish("UNAUTHORIZED");
      if (status === 403) return this.finish("PERMISSION_REVOKED");
      if (status === 404) return this.finish("NOT_FOUND");
      this.schedule(jump);
      return;
    }
    if (this.stopped) return;
    if (jump && seq > this.last) {
      this.last = seq;
      this.failedOpens = 0;
      this.o.onJump(seq);
    }
    this.open();
  }
}
