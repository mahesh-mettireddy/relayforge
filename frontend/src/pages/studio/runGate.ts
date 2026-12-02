import type { Rec } from "./kit";

export type RunMode = "dry_run" | "shadow" | "live";

export interface GateInput {
  /** Published revision of the workflow, from GET /v1/contracts/{id}/revisions. */
  published: Rec | undefined;
  /** Permissions from GET /v1/me. */
  canCreateRun: boolean;
  canReadActivations: boolean;
  /** Activation list state. */
  activations: { unavailable: boolean; pending: boolean; items: Rec[]; /** The list has more pages (next_cursor set), so it is incomplete. */ truncated?: boolean };
  /** Capability descriptors by id (effect_class), or undefined when they could not be read. */
  capabilities: Map<string, string> | undefined;
  now: number;
}

export interface GateResult {
  /** Why the mode is disabled, or null when the data allows it. The server still decides at admission. */
  reason: string | null;
  /** Non-blocking facts shown next to an enabled mode (capability class, action policy). */
  notes: string[];
}

const s = (r: Rec, k: string): string | undefined => (typeof r[k] === "string" && r[k] !== "" ? (r[k] as string) : undefined);

/** Reads the activation state the backend reports. effective_status wins over status. */
const statusOf = (a: Rec): string => (s(a, "effective_status") ?? s(a, "status") ?? "UNKNOWN").toUpperCase();

/**
 * Derives run enablement from backend data only: the published revision, /v1/me permissions, activation validity
 * (status, expiry, stale reason, revision match) and capability classes. It never enables a mode on a guess.
 * The admission response (403, 409) remains authoritative.
 */
export function evaluateRunGate(mode: RunMode, g: GateInput): GateResult {
  const notes: string[] = [];
  if (!g.published) return { reason: "No published revision exists.", notes };
  if (!g.canCreateRun) return { reason: "Your role does not include run:create.", notes };
  const pubId = s(g.published, "id");
  const mine = g.activations.items.filter((a) => s(a, "contract_revision_id") === pubId);
  const caps = mine.flatMap((a) => (Array.isArray(a.capability_ids) ? a.capability_ids.filter((c): c is string => typeof c === "string") : []));
  const writes = caps.filter((c) => g.capabilities?.get(c) === "WRITE");

  if (mode === "live") {
    if (!g.canReadActivations) return { reason: "Your role cannot read activations, so live eligibility cannot be checked.", notes };
    if (g.activations.unavailable) return { reason: "Activations are UNAVAILABLE, so live eligibility is unknown.", notes };
    if (g.activations.truncated) return { reason: "The activation list is longer than one page, so activation state is unknown. Live runs stay disabled until it can be read in full.", notes };
    if (g.activations.pending) return { reason: "Activations are still loading.", notes };
    if (mine.length === 0) {
      return {
        reason: g.activations.items.length > 0 ? "Activations exist only for other revisions of this workflow, not the published revision." : "No ACTIVE activation covers the published revision.",
        notes,
      };
    }
    const usable = mine.filter((a) => {
      const exp = s(a, "expires_at");
      return statusOf(a) === "ACTIVE" && !s(a, "stale_reason") && !(exp && Date.parse(exp) <= g.now);
    });
    if (usable.length === 0) {
      const a = mine[0]!;
      const st = statusOf(a);
      const exp = s(a, "expires_at");
      const why = st === "STALE" || s(a, "stale_reason") ? "is STALE (a dependency changed). Republish it." : exp && Date.parse(exp) <= g.now ? "has expired." : `is ${st}, not ACTIVE.`;
      return { reason: `No ACTIVE activation covers the published revision. The activation ${why}`, notes };
    }
    if (g.capabilities) {
      const known = g.capabilities;
      const missing = usable.flatMap((a) => (Array.isArray(a.capability_ids) ? a.capability_ids : [])).filter((c): c is string => typeof c === "string" && !known.has(c));
      if (missing.length > 0 && usable.every((a) => (Array.isArray(a.capability_ids) ? a.capability_ids : []).some((c) => typeof c === "string" && !known.has(c)))) {
        return { reason: `The activation includes ${missing.length} capability(ies) that are not available to you or no longer configured.`, notes };
      }
    }
    if (writes.length > 0) notes.push(`Includes ${writes.length} WRITE capability(ies). Each write action follows the approval policy and may wait for a decision.`);
  } else if (writes.length > 0) {
    notes.push(`This workflow has ${writes.length} WRITE capability(ies). In ${mode.replace("_", " ")} mode the server refuses writes (MODE_FORBIDS_WRITE).`);
  }
  const policy = g.published.approval_policy;
  if (policy && typeof policy === "object" && !Array.isArray(policy) && Object.keys(policy).length > 0) notes.push("The published revision defines an approval policy.");
  return { reason: null, notes };
}
