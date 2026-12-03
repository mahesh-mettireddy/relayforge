import type { StatusKey } from "../../components/StatusBadge";
import { type ActionView, actionStatusKey, type Run, type RunEvent } from "../runs/runModel";

export type NodeKind = "plan" | "context" | "policy" | "tool" | "approval" | "verification";

export interface MissionNode {
  id: string;
  kind: NodeKind;
  title: string;
  summary: string;
  /** Absent for nodes that have no status encoding in UI_UX_SPEC 2.2. */
  status?: StatusKey;
  actionId?: string;
  at?: string;
  x: number;
  y: number;
}
export interface MissionEdge {
  id: string;
  source: string;
  target: string;
}

const MAX_EVENTS = 500;

/** Applies one event. A repeated or older sequence changes nothing (API-S-05), so the list never holds a duplicate. */
export function applyEvent(events: readonly RunEvent[], e: RunEvent): readonly RunEvent[] {
  if (events.some((x) => x.sequence === e.sequence || x.event_id === e.event_id)) return events;
  const next = [...events, e].sort((a, b) => a.sequence - b.sequence);
  return next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next;
}

const COL = 260;
const ROW = 110;

function policyOf(a: ActionView): { summary: string; status: StatusKey } {
  switch (actionStatusKey(a)) {
    case "denied":
      return { summary: "Outcome: deny", status: "denied" };
    case "awaiting_approval":
      return { summary: "Outcome: approval required", status: "awaiting_approval" };
    case "proposed":
      return { summary: "Not evaluated yet", status: "proposed" };
    default:
      return { summary: "Outcome: allowed", status: "authorized" };
  }
}

function verificationOf(a: ActionView): { summary: string; status: StatusKey } | undefined {
  const r = a.receipt;
  if (!r) return undefined;
  if (r.attested || a.resolution_basis === "MANUAL_ATTESTATION") return { summary: "Manual attestation, not verified", status: "dispatched" };
  switch (r.verification_state) {
    case "VERIFIED_SUCCESS":
      return { summary: "Verified success", status: "verified" };
    case "VERIFIED_NO_EFFECT":
      return { summary: "Verified, no effect", status: "verified" };
    case "DISCREPANCY":
      return { summary: "Discrepancy", status: "outcome_unknown" };
    case "UNKNOWN":
      return { summary: "Outcome unknown", status: "outcome_unknown" };
    default:
      return { summary: "Verification pending", status: "dispatched" };
  }
}

/**
 * Derives the graph from persisted actions, attempts, receipts and the events seen (UI-59). It is a projection
 * of the same data the list shows (UI-60). Nothing is model generated.
 */
export function buildGraph(run: Run, actions: readonly ActionView[], events: readonly RunEvent[]): { nodes: MissionNode[]; edges: MissionEdge[] } {
  const nodes: MissionNode[] = [];
  const edges: MissionEdge[] = [];
  const link = (a: string, b: string) => edges.push({ id: `${a}->${b}`, source: a, target: b });
  const contextBuilds = events.filter((e) => e.type === "context.built").length;

  nodes.push({ id: "plan", kind: "plan", title: "Plan", summary: `Revision ${run.current_plan_revision ?? "UNKNOWN"}`, x: 0, y: 0 });
  nodes.push({
    id: "context",
    kind: "context",
    title: "Context",
    summary: contextBuilds > 0 ? `${contextBuilds} build(s) seen since load` : "No build seen since load",
    x: COL,
    y: 0,
  });
  link("plan", "context");

  actions.forEach((a, i) => {
    const y = i * ROW;
    const p = policyOf(a);
    const pid = `policy:${a.id}`;
    const tid = `tool:${a.id}`;
    nodes.push({ id: pid, kind: "policy", title: "Policy", summary: p.summary, status: p.status, actionId: a.id, x: COL * 2, y });
    nodes.push({ id: tid, kind: "tool", title: a.capability.key, summary: `${a.effect_class}, ${a.attempts.length} attempt(s)`, status: actionStatusKey(a), actionId: a.id, at: a.updated_at, x: COL * 3, y });
    link(i === 0 ? "context" : `tool:${actions[i - 1]!.id}`, pid);
    link(pid, tid);
    let last = tid;
    const approvalSeen = events.filter((e) => e.action_id === a.id && e.type.startsWith("approval."));
    if (actionStatusKey(a) === "awaiting_approval" || approvalSeen.length > 0) {
      const aid = `approval:${a.id}`;
      const latest = approvalSeen[approvalSeen.length - 1];
      const status: StatusKey = actionStatusKey(a) === "awaiting_approval" ? "awaiting_approval" : latest?.type === "approval.invalidated" ? "stale" : actionStatusKey(a);
      nodes.push({ id: aid, kind: "approval", title: "Approval", summary: status === "awaiting_approval" ? "Awaiting a reviewer" : "See the action", status, actionId: a.id, x: COL * 4, y });
      link(last, aid);
      last = aid;
    }
    const v = verificationOf(a);
    if (v) {
      const vid = `verification:${a.id}`;
      nodes.push({ id: vid, kind: "verification", title: "Verification", summary: v.summary, status: v.status, actionId: a.id, at: a.receipt?.verified_at ?? undefined, x: COL * 5, y });
      link(last, vid);
    }
  });
  return { nodes, edges };
}

export interface TimelineEntry {
  key: string;
  at: string;
  label: string;
  source: "live event" | "persisted";
  sequence?: number;
}

/** Merges live events with persisted attempt and receipt times. Event data payloads are never shown. */
export function buildTimeline(actions: readonly ActionView[], events: readonly RunEvent[]): TimelineEntry[] {
  const out: TimelineEntry[] = events.map((e) => ({ key: `e:${e.sequence}`, at: e.occurred_at, label: e.type, source: "live event", sequence: e.sequence }));
  for (const a of actions) {
    out.push({ key: `a:${a.id}`, at: a.created_at, label: `action proposed: ${a.capability.key}`, source: "persisted" });
    for (const t of a.attempts) {
      out.push({ key: `t:${a.id}:${t.attempt_no}:s`, at: t.started_at, label: `attempt ${t.attempt_no} started: ${a.capability.key}`, source: "persisted" });
      if (t.finished_at) out.push({ key: `t:${a.id}:${t.attempt_no}:f`, at: t.finished_at, label: `attempt ${t.attempt_no} ${t.state}: ${a.capability.key}`, source: "persisted" });
    }
  }
  return out.sort((x, y) => x.at.localeCompare(y.at) || (x.sequence ?? 0) - (y.sequence ?? 0));
}

/** Event types after which the run, action and command projections are refetched. */
export const REFRESH_EVENTS: ReadonlySet<string> = new Set([
  "run.status_changed", "plan.revised", "action.status_changed", "approval.requested", "approval.decided", "approval.invalidated",
  "attempt.started", "attempt.finished", "receipt.recorded", "command.accepted", "command.delivered", "command.applied", "command.rejected",
  "reconciliation.required", "reconciliation.resolved", "budget.updated", "clarification.requested", "proposal.received",
]);
