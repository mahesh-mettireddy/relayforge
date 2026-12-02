import { describe, expect, it } from "vitest";
import { toDisplayError } from "../../api/client";
import { applyEvent, buildGraph, REFRESH_EVENTS } from "../../pages/mission/missionModel";
import { commandPhase } from "../../pages/runs/CommandsPanel";
import type { Command, Run, RunEvent } from "../../pages/runs/runModel";
import { createRunStream, type RunSnapshotInfo } from "../../sse/runStream";
import captures from "./captures.json";

/**
 * Responses recorded from the real API (create_app on uvicorn, PostgreSQL 16 with the production Alembic
 * revisions 0001 to 0003, integration SHA b690bdd, no Temporal). They are recorded bytes, not hand written
 * fixtures. See docs/evidence/product-experience/real-backend-contract-capture.md for how they were produced.
 */
interface Capture { label: string; status: number; headers: Record<string, string | undefined>; body?: Record<string, unknown> | null; raw?: string }
const all = captures as unknown as Capture[];
const cap = (label: string): Capture => {
  const c = all.find((x) => x.label === label);
  if (!c) throw new Error(`missing capture ${label}`);
  return c;
};

describe("recorded real-backend responses: runs", () => {
  it("run admission answers 202 with links and the replay carries Idempotent-Replayed", () => {
    const first = cap("admit_run");
    const again = cap("admit_run_replay");
    expect(first.status).toBe(202);
    expect(Object.keys(first.body!).sort()).toEqual(["events_link", "revision", "run_id", "status", "status_link"]);
    expect(again.body!.run_id).toBe(first.body!.run_id);
    expect(again.headers["idempotent-replayed"]).toBe("true");
    expect(first.headers["idempotent-replayed"]).toBeUndefined();
  });

  it("a rejected admission shows code, retryable and field codes only", () => {
    const c = cap("admit_run_invalid");
    const d = toDisplayError(c.status, c.body);
    expect(d.code).toBe("VALIDATION_FAILED");
    expect(d.retryable).toBe(false);
    expect(d.fieldErrors).toEqual([{ field: "mode", code: "LITERAL_ERROR" }]);
  });

  it("the run snapshot has exactly the keys the Run contract requires", () => {
    const run = cap("get_run").body as unknown as Run;
    expect(Object.keys(run).sort()).toEqual(
      ["active_step_id", "applied_command_seq", "budgets", "contract_revision_id", "created_at", "current_plan_revision", "goal", "goal_revision", "id", "last_event_sequence", "links", "mode", "pause_reason", "pause_requested", "pending_command_count", "projected_at", "revision", "status", "status_reason", "terminal_at", "unresolved_effect_count", "updated_at"].sort(),
    );
  });

  it("a stale control revision and a missing run are shown through the envelope", () => {
    const stale = cap("command_stale_revision");
    const d = toDisplayError(stale.status, stale.body);
    expect(d.code).toBe("REVISION_CONFLICT");
    expect(toDisplayError(404, cap("get_run_missing").body).code).toBe("NOT_FOUND");
    expect(toDisplayError(409, cap("sse_cursor_ahead").body).code).toBe("STREAM_CURSOR_AHEAD");
  });
});

describe("recorded real-backend responses: commands", () => {
  it("a stored PAUSE and CANCEL read as pending, never as applied", () => {
    const pause = cap("command_pause").body as unknown as Command;
    const cancel = cap("cancel").body as unknown as Command;
    for (const c of [pause, cancel]) {
      expect(c.state).toBe("PERSISTED");
      const p = commandPhase(c);
      expect(p.applied).toBe(false);
      expect(p.pending).toBe(true);
      expect(p.label).toMatch(/not delivered or applied/);
    }
  });

  it("the run reports the pending commands while its status is unchanged", () => {
    const run = cap("get_run_after_cancel").body as unknown as Run;
    expect(run.pending_command_count).toBe(2);
    expect(run.pause_requested).toBe(true);
    expect(run.status).toBe("QUEUED");
  });

  it("a payload validation failure keeps the payload field path", () => {
    const c = cap("command_invalid");
    expect(toDisplayError(c.status, c.body).fieldErrors).toEqual([{ field: "payload.new_limit", code: "MISSING" }]);
  });

  it("the command list page parses as Page_Command", () => {
    const page = cap("list_commands").body as { items: Command[]; next_cursor: string | null };
    expect(page.items).toHaveLength(1);
    expect(page.next_cursor).toBeNull();
  });
});

describe("recorded real-backend event stream", () => {
  const sse = cap("sse_from_0");
  const RUN = (cap("admit_run").body as { run_id: string }).run_id;

  function play(raw: string) {
    const applied: number[] = [];
    const snapshots: number[] = [];
    let snap = 0;
    const stream = createRunStream<RunSnapshotInfo>({
      runId: RUN,
      url: "http://localhost/v1/runs/x/events",
      fetchSnapshot: () => Promise.resolve({ lastEventSequence: [0, 5][Math.min(snap++, 1)]! }),
      onSnapshot: (s) => snapshots.push(s.lastEventSequence),
      onEvent: (e) => applied.push(e.sequence),
      fetchImpl: (() => Promise.resolve(new Response(raw, { status: 200, headers: { "content-type": "text/event-stream" } }))) as typeof fetch,
      setTimer: () => 0,
      clearTimer: () => {},
    });
    return { stream, applied, snapshots };
  }
  const settle = async () => {
    for (let i = 0; i < 12; i++) await new Promise((r) => setTimeout(r, 0));
  };

  it("applies the recorded frames once and in order, ignoring retry and keepalive lines", async () => {
    expect(sse.headers["content-type"]).toContain("text/event-stream");
    expect(sse.raw).toContain(": keepalive");
    const { stream, applied } = play(sse.raw!);
    stream.start();
    await settle();
    stream.close();
    expect(applied).toEqual([1, 2, 3, 4, 5]);
  });

  it("drops a duplicate of every recorded frame", async () => {
    const frames = sse.raw!.split("\n\n").filter((f) => f.includes("data: "));
    const doubled = frames.flatMap((f) => [f, f]).join("\n\n") + "\n\n";
    const { stream, applied } = play(doubled);
    stream.start();
    await settle();
    stream.close();
    expect(applied).toEqual([1, 2, 3, 4, 5]);
  });

  it("holds an out-of-order recorded frame until its gap fills", async () => {
    const frames = sse.raw!.split("\n\n").filter((f) => f.includes("data: "));
    const swapped = [frames[0]!, frames[2]!, frames[1]!, ...frames.slice(3)].join("\n\n") + "\n\n";
    const { stream, applied } = play(swapped);
    stream.start();
    await settle();
    stream.close();
    expect(applied).toEqual([1, 2, 3, 4, 5]);
  });

  it("every recorded event type refreshes the projection or is a known no-refresh type", () => {
    const events = sse.raw!.split("\n\n").flatMap((f) => (f.match(/^data: (.*)$/m) ? [JSON.parse(f.match(/^data: (.*)$/m)![1]!) as RunEvent] : []));
    expect(events.map((e) => e.type)).toEqual(["run.created", "command.accepted", "command.accepted", "run.status_changed", "plan.revised"]);
    expect(events.filter((e) => !REFRESH_EVENTS.has(e.type)).map((e) => e.type)).toEqual(["run.created"]);
    const list = events.reduce<readonly RunEvent[]>((acc, e) => applyEvent(applyEvent(acc, e), e), []);
    expect(list.map((e) => e.sequence)).toEqual([1, 2, 3, 4, 5]);
  });

  it("builds the graph from a recorded run and no actions without inventing nodes", () => {
    const run = cap("get_run_after_events").body as unknown as Run;
    const { nodes } = buildGraph(run, [], []);
    expect(nodes.map((n) => n.id)).toEqual(["plan", "context"]);
    expect(nodes[0]!.summary).toBe("Revision UNKNOWN");
  });
});
