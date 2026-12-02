import type { components } from "../api/generated/schema";
import { SseParser } from "./parser";

export type RunEvent = components["schemas"]["RunEvent"];
type RunEventType = components["schemas"]["RunEventType"];

/** Terminal reasons of `stream.closing` after which the client must not reconnect (API-S-08). */
const TERMINAL_REASONS = new Set(["AUTH_EXPIRED", "PERMISSION_REVOKED", "SESSION_REVOKED"]);

export type StreamState = "idle" | "snapshot" | "connecting" | "connected" | "reconnecting" | "stale" | "closed";

export interface RunSnapshotInfo {
  /** Run.last_event_sequence from one consistent view (DATA-CAS-04). */
  lastEventSequence: number;
  /** Run.projected_at, for the freshness display (API-S-11). */
  projectedAt?: string;
}

export interface RunStreamOptions<S extends RunSnapshotInfo> {
  runId: string;
  /** Full URL of GET /v1/runs/{id}/events. */
  url: string;
  /** Reads GET /v1/runs/{id}. Called at start and on every resync. */
  fetchSnapshot: (signal: AbortSignal) => Promise<S>;
  /** Receives each snapshot. The consumer replaces its state with it. */
  onSnapshot: (snapshot: S) => void;
  /** Receives each in-order event once. */
  onEvent: (event: RunEvent) => void;
  onState?: (state: StreamState, info: { lastEventAt?: string; reason?: string }) => void;
  fetchImpl?: typeof fetch;
  /** Maximum out-of-order events held while waiting for a gap to fill. Beyond it the stream resyncs. */
  maxBuffered?: number;
  /** Milliseconds an out-of-order event may wait for its gap to fill before the stream resyncs. */
  gapTimeoutMs?: number;
  /** Called when the snapshot read fails with 401 or 403. The stream closes and does not retry. */
  onAuthFailure?: (status: 401 | 403) => void;
  baseDelayMs?: number;
  maxDelayMs?: number;
  /** Failed reconnect attempts before the state becomes `stale`. */
  staleAfterAttempts?: number;
  /** Injectable for tests. */
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (t: unknown) => void;
}

export interface RunStream {
  start: () => void;
  close: () => void;
  /** Highest sequence applied so far. */
  readonly watermark: number;
  readonly state: StreamState;
}

/** Event type names from the contract, used to validate incoming messages. */
export const RUN_EVENT_TYPES = [
  "run.created", "run.status_changed", "plan.revised", "proposal.received", "proposal.rejected",
  "clarification.requested", "action.status_changed", "approval.requested", "approval.decided",
  "approval.invalidated", "attempt.started", "attempt.finished", "receipt.recorded", "command.accepted",
  "command.delivered", "command.applied", "command.rejected", "reconciliation.required",
  "reconciliation.resolved", "budget.updated", "context.built", "connector.health_changed",
  "activation.changed", "activation.invalidated",
] as const satisfies readonly RunEventType[];

const KNOWN = new Set<string>(RUN_EVENT_TYPES);

function parseRunEvent(data: string): RunEvent | undefined {
  let v: unknown;
  try {
    v = JSON.parse(data);
  } catch {
    return undefined;
  }
  if (!v || typeof v !== "object") return undefined;
  const e = v as Record<string, unknown>;
  if (
    typeof e.event_id !== "string" ||
    typeof e.run_id !== "string" ||
    typeof e.sequence !== "number" ||
    !Number.isInteger(e.sequence) ||
    typeof e.type !== "string" ||
    !KNOWN.has(e.type) ||
    typeof e.occurred_at !== "string" ||
    typeof e.control_revision !== "number"
  ) {
    return undefined;
  }
  return e as unknown as RunEvent;
}

type Outcome = "ended" | "resync" | "terminal";

/**
 * Run event stream client (API-S-01 to API-S-12). It reads a snapshot, then opens the stream after the
 * snapshot's sequence. It applies only the next sequence, drops duplicates and older events, buffers a
 * bounded number of early events, and takes a new snapshot on a gap overflow, `stream.snapshot_required`,
 * 410 or 409. Disconnects reconnect with backoff and Last-Event-ID. Authentication is the same-origin
 * session cookie. No token is placed in the URL.
 */
export function createRunStream<S extends RunSnapshotInfo>(opts: RunStreamOptions<S>): RunStream {
  const maxBuffered = opts.maxBuffered ?? 64;
  const baseDelay = opts.baseDelayMs ?? 500;
  const gapTimeout = opts.gapTimeoutMs ?? 10000;
  const maxDelay = opts.maxDelayMs ?? 15000;
  const staleAfter = opts.staleAfterAttempts ?? 3;
  const setTimer = opts.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = opts.clearTimer ?? ((t) => clearTimeout(t as ReturnType<typeof setTimeout>));
  const doFetch = opts.fetchImpl ?? ((i: RequestInfo | URL, init?: RequestInit) => fetch(i, init));

  let state: StreamState = "idle";
  let watermark = -1;
  let lastEventAt: string | undefined;
  let closed = false;
  let abort: AbortController | undefined;
  let timer: unknown;
  let attempts = 0;
  let gapTimer: unknown;
  let onGapTimeout: (() => void) | undefined;
  let needSnapshot = true;
  const buffer = new Map<number, RunEvent>();

  const setState = (s: StreamState, reason?: string) => {
    state = s;
    opts.onState?.(s, { ...(lastEventAt ? { lastEventAt } : {}), ...(reason ? { reason } : {}) });
  };

  const clearGapTimer = () => {
    if (gapTimer !== undefined) clearTimer(gapTimer);
    gapTimer = undefined;
  };
  const armGapTimer = () => {
    if (gapTimer !== undefined || gapTimeout <= 0) return;
    gapTimer = setTimer(() => {
      gapTimer = undefined;
      if (buffer.size > 0) onGapTimeout?.();
    }, gapTimeout);
  };

  const apply = (e: RunEvent) => {
    watermark = e.sequence;
    lastEventAt = e.occurred_at;
    opts.onEvent(e);
  };

  /** Returns true when the buffer overflowed and a resync is needed. */
  const accept = (e: RunEvent): boolean => {
    if (e.run_id !== opts.runId) return false; // other run: never applied
    if (e.sequence <= watermark) return false; // duplicate or older
    if (e.sequence === watermark + 1) {
      apply(e);
      for (let next = watermark + 1; buffer.has(next); next = watermark + 1) {
        const b = buffer.get(next)!;
        buffer.delete(next);
        apply(b);
      }
      for (const k of buffer.keys()) if (k <= watermark) buffer.delete(k);
      if (buffer.size === 0) clearGapTimer();
      return false;
    }
    buffer.set(e.sequence, e);
    armGapTimer();
    return buffer.size > maxBuffered;
  };

  const handleMessage = (event: string, data: string): Outcome | undefined => {
    if (event === "stream.snapshot_required") return "resync";
    if (event === "stream.closing") {
      let reason: string | undefined;
      try {
        const p = JSON.parse(data) as { reason?: unknown };
        if (typeof p.reason === "string") reason = p.reason;
      } catch {
        /* a closing message without a body is treated as a plain disconnect */
      }
      if (reason && TERMINAL_REASONS.has(reason)) {
        setState("closed", reason);
        return "terminal";
      }
      return "ended";
    }
    const parsed = parseRunEvent(data);
    if (!parsed) return undefined; // unknown or malformed message: ignored
    return accept(parsed) ? "resync" : undefined;
  };

  const readStream = async (res: Response, signal: AbortSignal): Promise<Outcome> => {
    if (!res.body) return "ended";
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    const onAbort = () => void reader.cancel().catch(() => {});
    signal.addEventListener("abort", onAbort, { once: true });
    let gapExpired = false;
    onGapTimeout = () => {
      gapExpired = true;
      onAbort();
    };
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (gapExpired) return "resync";
        if (done) return "ended";
        for (const m of parser.push(decoder.decode(value, { stream: true }))) {
          const outcome = handleMessage(m.event, m.data);
          if (outcome) return outcome;
        }
      }
    } finally {
      onGapTimeout = undefined;
      clearGapTimer();
      signal.removeEventListener("abort", onAbort);
      void reader.cancel().catch(() => {});
    }
  };

  const schedule = () => {
    if (closed) return;
    attempts += 1;
    const delay = Math.min(maxDelay, baseDelay * 2 ** (attempts - 1));
    setState(attempts >= staleAfter ? "stale" : "reconnecting");
    timer = setTimer(() => void run(), delay);
  };

  const run = async (): Promise<void> => {
    if (closed) return;
    abort = new AbortController();
    const { signal } = abort;
    try {
      if (needSnapshot) {
        setState("snapshot");
        let snap: S;
        try {
          snap = await opts.fetchSnapshot(signal);
        } catch (err) {
          const e = err as { status?: unknown; display?: { status?: unknown } } | null;
          const status = e?.status ?? e?.display?.status;
          if (!closed && (status === 401 || status === 403)) {
            setState("closed", String(status));
            opts.onAuthFailure?.(status);
            return;
          }
          throw err;
        }
        if (closed) return;
        buffer.clear();
        watermark = snap.lastEventSequence;
        needSnapshot = false;
        opts.onSnapshot(snap);
      }
      setState("connecting");
      const headers: Record<string, string> = { Accept: "text/event-stream" };
      if (watermark >= 0) headers["Last-Event-ID"] = String(watermark);
      const res = await doFetch(opts.url, { headers, credentials: "same-origin", signal });
      if (closed) return;
      if (res.status === 410 || res.status === 409) {
        needSnapshot = true;
        schedule();
        return;
      }
      if (res.status === 401 || res.status === 403 || res.status === 404) {
        setState("closed", String(res.status));
        return;
      }
      if (!res.ok) throw new Error(`stream ${res.status}`);
      attempts = 0;
      setState("connected");
      const outcome = await readStream(res, signal);
      if (closed) return;
      if (outcome === "terminal") return;
      if (outcome === "resync") {
        needSnapshot = true;
      }
      schedule();
    } catch {
      if (closed) return;
      schedule();
    }
  };

  return {
    start() {
      if (closed || state !== "idle") return;
      void run();
    },
    close() {
      closed = true;
      if (timer !== undefined) clearTimer(timer);
      clearGapTimer();
      abort?.abort();
      buffer.clear();
      if (state !== "closed") setState("closed");
    },
    get watermark() {
      return watermark;
    },
    get state() {
      return state;
    },
  };
}
