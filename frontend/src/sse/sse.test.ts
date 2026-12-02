import { describe, expect, it } from "vitest";
import { SseParser } from "./parser";
import { createRunStream, type RunEvent, type RunSnapshotInfo, type StreamState } from "./runStream";

const RUN = "11111111-1111-4111-8111-111111111111";
const ev = (sequence: number, extra: Partial<RunEvent> = {}): RunEvent => ({
  event_id: `e-${sequence}`,
  run_id: RUN,
  sequence,
  type: "run.status_changed",
  occurred_at: `2025-01-01T00:00:${String(sequence).padStart(2, "0")}Z`,
  control_revision: 1,
  ...extra,
});
const frame = (e: RunEvent) => `id: ${e.sequence}\nevent: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`;

/** One scripted connection: push text, then end or error it. */
function connection() {
  const enc = new TextEncoder();
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
  return {
    response: new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } }),
    push: (t: string) => {
      try {
        ctrl.enqueue(enc.encode(t));
      } catch {
        /* the reader cancelled the stream */
      }
    },
    end: () => ctrl.close(),
  };
}

const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle() {
  for (let i = 0; i < 8; i++) await tick();
}

function harness(opts: { snapshots: number[]; responses: (Response | (() => Response))[]; maxBuffered?: number; staleAfterAttempts?: number; gapTimeoutMs?: number; fetchSnapshot?: () => Promise<RunSnapshotInfo>; onAuthFailure?: (s: 401 | 403) => void }) {
  const applied: number[] = [];
  const snapshots: number[] = [];
  const states: StreamState[] = [];
  const requests: { lastEventId: string | null; accept: string | null }[] = [];
  const timers: (() => void)[] = [];
  let snap = 0;
  let resp = 0;
  const fetchImpl = ((_u: RequestInfo | URL, init?: RequestInit) => {
    const h = new Headers(init?.headers);
    requests.push({ lastEventId: h.get("last-event-id"), accept: h.get("accept") });
    const r = opts.responses[resp++];
    if (!r) return Promise.reject(new Error("no more responses"));
    return Promise.resolve(typeof r === "function" ? r() : r);
  }) as typeof fetch;
  const stream = createRunStream<RunSnapshotInfo>({
    runId: RUN,
    url: "http://localhost/v1/runs/x/events",
    fetchSnapshot: opts.fetchSnapshot ?? (() => Promise.resolve({ lastEventSequence: opts.snapshots[Math.min(snap++, opts.snapshots.length - 1)]! })),
    onSnapshot: (s) => snapshots.push(s.lastEventSequence),
    onEvent: (e) => applied.push(e.sequence),
    onState: (s) => states.push(s),
    fetchImpl,
    setTimer: (fn) => {
      timers.push(fn);
      return fn;
    },
    clearTimer: (t) => {
      const i = timers.indexOf(t as () => void);
      if (i >= 0) timers.splice(i, 1);
    },
    ...(opts.gapTimeoutMs !== undefined ? { gapTimeoutMs: opts.gapTimeoutMs } : {}),
    ...(opts.onAuthFailure ? { onAuthFailure: opts.onAuthFailure } : {}),
    ...(opts.maxBuffered !== undefined ? { maxBuffered: opts.maxBuffered } : {}),
    ...(opts.staleAfterAttempts !== undefined ? { staleAfterAttempts: opts.staleAfterAttempts } : {}),
  });
  return { stream, applied, snapshots, states, requests, timers };
}

describe("SseParser", () => {
  it("parses messages across chunks and ignores comments and retry", () => {
    const p = new SseParser();
    expect(p.push(": keepalive\nretry: 3000\nid: 4\nev")).toEqual([]);
    expect(p.push("ent: run.created\ndata: {\"a\":1}\n")).toEqual([]);
    expect(p.push("\n")).toEqual([{ id: "4", event: "run.created", data: '{"a":1}' }]);
    expect(p.retryMs).toBe(3000);
  });
  it("handles CRLF and multi-line data", () => {
    const p = new SseParser();
    expect(p.push("data: a\r\ndata: b\r\n\r\n")).toEqual([{ event: "message", data: "a\nb" }]);
  });
});

describe("run stream", () => {
  it("starts from the snapshot watermark and sends Last-Event-ID", async () => {
    const c = connection();
    const h = harness({ snapshots: [5], responses: [c.response] });
    h.stream.start();
    await settle();
    expect(h.snapshots).toEqual([5]);
    expect(h.requests[0]).toEqual({ lastEventId: "5", accept: "text/event-stream" });
    c.push(frame(ev(6)) + frame(ev(7)));
    await settle();
    expect(h.applied).toEqual([6, 7]);
    expect(h.stream.watermark).toBe(7);
    h.stream.close();
  });

  it("ignores duplicates, older events and events of another run", async () => {
    const c = connection();
    const h = harness({ snapshots: [5], responses: [c.response] });
    h.stream.start();
    await settle();
    c.push(frame(ev(5)) + frame(ev(6)) + frame(ev(6)) + frame(ev(4)) + frame(ev(7, { run_id: "other" })) + frame(ev(7)));
    c.push(": keepalive\n\n");
    await settle();
    expect(h.applied).toEqual([6, 7]);
    h.stream.close();
  });

  it("ignores malformed and unknown-type messages", async () => {
    const c = connection();
    const h = harness({ snapshots: [0], responses: [c.response] });
    h.stream.start();
    await settle();
    c.push("event: run.created\ndata: not json\n\n");
    c.push(`event: bogus\ndata: ${JSON.stringify({ ...ev(1), type: "bogus" })}\n\n`);
    c.push(frame(ev(1)));
    await settle();
    expect(h.applied).toEqual([1]);
    h.stream.close();
  });

  it("buffers a short gap and applies in order once it fills", async () => {
    const c = connection();
    const h = harness({ snapshots: [0], responses: [c.response] });
    h.stream.start();
    await settle();
    c.push(frame(ev(2)) + frame(ev(3)));
    await settle();
    expect(h.applied).toEqual([]);
    c.push(frame(ev(1)));
    await settle();
    expect(h.applied).toEqual([1, 2, 3]);
    h.stream.close();
  });

  it("resyncs when a small gap does not fill before the gap timer fires", async () => {
    const c1 = connection();
    const c2 = connection();
    const h = harness({ snapshots: [0, 3], responses: [c1.response, c2.response], gapTimeoutMs: 1000 });
    h.stream.start();
    await settle();
    c1.push(frame(ev(1)) + frame(ev(3)));
    await settle();
    expect(h.applied).toEqual([1]);
    expect(h.timers.length).toBe(1);
    h.timers.shift()!();
    await settle();
    h.timers.shift()!(); // reconnect after the forced resync
    await settle();
    expect(h.snapshots).toEqual([0, 3]);
    h.stream.close();
  });

  it("stops without retrying when the snapshot returns 401 and reports it", async () => {
    const seen: number[] = [];
    const h = harness({
      snapshots: [0],
      responses: [],
      fetchSnapshot: () => Promise.reject({ display: { status: 401 } }),
      onAuthFailure: (s) => seen.push(s),
    });
    h.stream.start();
    await settle();
    expect(seen).toEqual([401]);
    expect(h.stream.state).toBe("closed");
    expect(h.timers.length).toBe(0);
  });

  it("takes a new snapshot when a gap overflows the buffer", async () => {
    const c1 = connection();
    const c2 = connection();
    const h = harness({ snapshots: [0, 20], responses: [c1.response, c2.response], maxBuffered: 2 });
    h.stream.start();
    await settle();
    c1.push(frame(ev(5)) + frame(ev(6)) + frame(ev(7)));
    await settle();
    expect(h.applied).toEqual([]);
    h.timers.shift()!();
    await settle();
    expect(h.snapshots).toEqual([0, 20]);
    expect(h.requests[1]?.lastEventId).toBe("20");
    c2.push(frame(ev(21)));
    await settle();
    expect(h.applied).toEqual([21]);
    h.stream.close();
  });

  it("resyncs on stream.snapshot_required", async () => {
    const c1 = connection();
    const c2 = connection();
    const h = harness({ snapshots: [3, 9], responses: [c1.response, c2.response] });
    h.stream.start();
    await settle();
    c1.push('event: stream.snapshot_required\ndata: {}\n\n');
    await settle();
    h.timers.shift()!();
    await settle();
    expect(h.snapshots).toEqual([3, 9]);
    expect(h.stream.watermark).toBe(9);
    h.stream.close();
  });

  it.each([410, 409])("resyncs on HTTP %i", async (status) => {
    const c2 = connection();
    const h = harness({ snapshots: [3, 12], responses: [new Response(null, { status }), c2.response] });
    h.stream.start();
    await settle();
    expect(h.states.at(-1)).toBe("reconnecting");
    h.timers.shift()!();
    await settle();
    expect(h.snapshots).toEqual([3, 12]);
    expect(h.requests[1]?.lastEventId).toBe("12");
    h.stream.close();
  });

  it("reconnects after a disconnect with the last applied sequence and no new snapshot", async () => {
    const c1 = connection();
    const c2 = connection();
    const h = harness({ snapshots: [0], responses: [c1.response, c2.response] });
    h.stream.start();
    await settle();
    c1.push(frame(ev(1)) + frame(ev(2)));
    c1.end();
    await settle();
    expect(h.states.at(-1)).toBe("reconnecting");
    h.timers.shift()!();
    await settle();
    expect(h.snapshots).toEqual([0]);
    expect(h.requests[1]?.lastEventId).toBe("2");
    c2.push(frame(ev(2)) + frame(ev(3)));
    await settle();
    expect(h.applied).toEqual([1, 2, 3]);
    expect(h.states.at(-1)).toBe("connected");
    h.stream.close();
  });

  it("becomes stale after repeated failed reconnects and backs off", async () => {
    const h = harness({ snapshots: [0], responses: [], staleAfterAttempts: 2 });
    h.stream.start();
    await settle();
    expect(h.states.at(-1)).toBe("reconnecting");
    h.timers.shift()!();
    await settle();
    expect(h.states.at(-1)).toBe("stale");
    h.stream.close();
  });

  it("does not reconnect after stream.closing with a revoked reason, and stops on 401", async () => {
    const c = connection();
    const h = harness({ snapshots: [0], responses: [c.response] });
    h.stream.start();
    await settle();
    c.push('event: stream.closing\ndata: {"reason":"SESSION_REVOKED"}\n\n');
    await settle();
    expect(h.stream.state).toBe("closed");
    expect(h.timers).toHaveLength(0);

    const h2 = harness({ snapshots: [0], responses: [new Response(null, { status: 401 })] });
    h2.stream.start();
    await settle();
    expect(h2.stream.state).toBe("closed");
    expect(h2.timers).toHaveLength(0);
  });

  it("reconnects after stream.closing SLOW_CLIENT", async () => {
    const c = connection();
    const h = harness({ snapshots: [0], responses: [c.response] });
    h.stream.start();
    await settle();
    c.push('event: stream.closing\ndata: {"reason":"SLOW_CLIENT"}\n\n');
    await settle();
    expect(h.stream.state).toBe("reconnecting");
    h.stream.close();
  });

  it("close() stops applying events and cancels the retry timer", async () => {
    const c = connection();
    const h = harness({ snapshots: [0], responses: [c.response] });
    h.stream.start();
    await settle();
    h.stream.close();
    c.push(frame(ev(1)));
    await settle();
    expect(h.applied).toEqual([]);
    expect(h.stream.state).toBe("closed");
  });
});
