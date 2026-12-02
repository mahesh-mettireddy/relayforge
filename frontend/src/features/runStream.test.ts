import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeEvent, RUN_ID } from "../testing/fixtures";
import {
  applyEvent,
  backoffMs,
  BACKOFF_MAX_MS,
  ES_CLOSED,
  ES_CONNECTING,
  type EventSourceLike,
  initialStreamData,
  MAX_BUFFERED_EVENTS,
  RunStream,
  type StopReason,
  type StreamStatus,
} from "./runStream";

describe("applyEvent (API-S-05)", () => {
  it("applies the next contiguous sequence", () => {
    const r = applyEvent(initialStreamData(3), makeEvent(4));
    expect(r.kind).toBe("applied");
    expect(r.state.lastSequence).toBe(4);
    expect(r.state.lastEventAt).toBe(makeEvent(4).occurred_at);
  });
  it("ignores duplicates and older events", () => {
    const s = applyEvent(initialStreamData(3), makeEvent(4)).state;
    expect(applyEvent(s, makeEvent(4)).kind).toBe("ignored");
    expect(applyEvent(s, makeEvent(2)).kind).toBe("ignored");
  });
  it("reports a skipped sequence as a gap and does not apply it", () => {
    const r = applyEvent(initialStreamData(3), makeEvent(6));
    expect(r.kind).toBe("gap");
    expect(r.state.lastSequence).toBe(3);
  });
  it("bounds the buffered events", () => {
    let s = initialStreamData(0);
    for (let i = 1; i <= MAX_BUFFERED_EVENTS + 5; i++) s = applyEvent(s, makeEvent(i)).state;
    expect(s.events).toHaveLength(MAX_BUFFERED_EVENTS);
    expect(s.events[0]?.sequence).toBe(6);
  });
});

describe("backoffMs", () => {
  it("uses full jitter under an exponential cap", () => {
    expect(backoffMs(0, () => 0.5)).toBe(500);
    expect(backoffMs(3, () => 0.5)).toBe(4000);
    expect(backoffMs(20, () => 0.999)).toBeLessThan(BACKOFF_MAX_MS);
    expect(backoffMs(2, () => 0)).toBe(0);
  });
});

class FakeSource implements EventSourceLike {
  readyState = ES_CONNECTING;
  onopen: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  closed = false;
  private listeners = new Map<string, ((e: MessageEvent<string>) => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: string, l: (e: MessageEvent<string>) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), l]);
  }
  close() {
    this.closed = true;
    this.readyState = ES_CLOSED;
  }
  open() {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }
  emit(type: string, data: unknown) {
    for (const l of this.listeners.get(type) ?? []) l(new MessageEvent(type, { data: JSON.stringify(data) }));
  }
  /** The browser gives up after an HTTP error (410, 409, 429 ...). */
  fail() {
    this.readyState = ES_CLOSED;
    this.onerror?.(new Event("error"));
  }
}

describe("RunStream", () => {
  const sources: FakeSource[] = [];
  const events: number[] = [];
  const statuses: [StreamStatus, StopReason | undefined][] = [];
  const jumps: number[] = [];
  let snapshotSeq = 10;
  let snapshotError: { status: number | null } | null = null;

  const make = (after = 3) =>
    new RunStream({
      runId: RUN_ID,
      after,
      createSource: (url) => {
        const s = new FakeSource(url);
        sources.push(s);
        return s;
      },
      resnapshot: async () => {
        if (snapshotError) throw snapshotError;
        return snapshotSeq;
      },
      onEvent: (e) => events.push(e.sequence),
      onJump: (s) => jumps.push(s),
      onStatus: (s, stop) => statuses.push([s, stop]),
      random: () => 0.5,
    });

  beforeEach(() => {
    vi.useFakeTimers();
    sources.length = 0;
    events.length = 0;
    statuses.length = 0;
    jumps.length = 0;
    snapshotSeq = 10;
    snapshotError = null;
  });
  afterEach(() => vi.useRealTimers());

  it("opens after the snapshot sequence and delivers contiguous events once", () => {
    make(3).start();
    const s = sources[0]!;
    expect(s.url).toBe(`/v1/runs/${RUN_ID}/events?after=3`);
    s.open();
    s.emit("run.status_changed", makeEvent(4));
    s.emit("run.status_changed", makeEvent(4));
    s.emit("run.status_changed", makeEvent(5));
    expect(events).toEqual([4, 5]);
    expect(statuses.at(-1)?.[0]).toBe("live");
  });

  it("drops events of another run and malformed data", () => {
    make(0).start();
    const s = sources[0]!;
    s.emit("run.status_changed", makeEvent(1, { run_id: "33333333-3333-4333-8333-333333333333" }));
    s.emit("run.status_changed", { nonsense: true });
    expect(events).toEqual([]);
  });

  it("leaves reconnects to the browser while it is retrying", () => {
    make().start();
    const s = sources[0]!;
    s.readyState = ES_CONNECTING;
    s.onerror?.(new Event("error"));
    expect(sources).toHaveLength(1);
    expect(statuses.at(-1)?.[0]).toBe("reconnecting");
  });

  it("reopens from the last applied sequence after the browser gives up", async () => {
    make(3).start();
    sources[0]!.emit("run.status_changed", makeEvent(4));
    sources[0]!.fail();
    await vi.advanceTimersByTimeAsync(5000);
    expect(sources).toHaveLength(2);
    expect(sources[1]!.url).toBe(`/v1/runs/${RUN_ID}/events?after=4`);
    expect(jumps).toEqual([]);
  });

  it("jumps to a new snapshot when the cursor keeps failing (expired or ahead)", async () => {
    make(3).start();
    sources[0]!.fail();
    await vi.advanceTimersByTimeAsync(5000);
    sources[1]!.fail();
    await vi.advanceTimersByTimeAsync(5000);
    expect(jumps).toEqual([10]);
    expect(sources[2]!.url).toBe(`/v1/runs/${RUN_ID}/events?after=10`);
  });

  it("resnapshots on stream.snapshot_required and on a gap", async () => {
    make(3).start();
    sources[0]!.emit("stream.snapshot_required", { reason: "CURSOR_EXPIRED" });
    await vi.advanceTimersByTimeAsync(5000);
    expect(jumps).toEqual([10]);
    snapshotSeq = 20;
    sources[1]!.emit("run.status_changed", makeEvent(12));
    await vi.advanceTimersByTimeAsync(5000);
    expect(events).toEqual([]);
    expect(jumps).toEqual([10, 20]);
    expect(sources[2]!.url).toBe(`/v1/runs/${RUN_ID}/events?after=20`);
  });

  it("reconnects after SLOW_CLIENT without skipping events", async () => {
    make(3).start();
    sources[0]!.emit("stream.closing", { reason: "SLOW_CLIENT" });
    await vi.advanceTimersByTimeAsync(5000);
    expect(sources[1]!.url).toBe(`/v1/runs/${RUN_ID}/events?after=3`);
    expect(jumps).toEqual([]);
  });

  it.each(["AUTH_EXPIRED", "PERMISSION_REVOKED", "SESSION_REVOKED"] as const)("stops on %s", async (reason) => {
    make().start();
    sources[0]!.emit("stream.closing", { reason });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sources).toHaveLength(1);
    expect(statuses.at(-1)).toEqual(["stopped", reason]);
  });

  it.each([[401, "UNAUTHORIZED"], [403, "PERMISSION_REVOKED"], [404, "NOT_FOUND"]] as const)("stops when the snapshot answers %i", async (status, stop) => {
    make().start();
    snapshotError = { status };
    sources[0]!.fail();
    await vi.advanceTimersByTimeAsync(5000);
    expect(sources).toHaveLength(1);
    expect(statuses.at(-1)).toEqual(["stopped", stop]);
  });

  it("stop() closes the source and cancels a pending reconnect", async () => {
    const st = make();
    st.start();
    sources[0]!.fail();
    st.stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(sources).toHaveLength(1);
    expect(sources[0]!.closed).toBe(true);
  });
});
