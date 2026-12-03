import { isInvalid, parseActivation, type EffectClass, type ParsedActivation } from "./activationDto";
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
  /** Capability descriptors by id (effect_class), or undefined when they could not be read or were malformed. */
  capabilities: Map<string, EffectClass> | undefined;
  /** Epoch milliseconds. Injected so the gate is pure. */
  now: number;
}

export interface GateResult {
  /** Why the mode is disabled, or null when the data allows it. The server still decides at admission. */
  reason: string | null;
  /** Non-blocking facts shown next to an enabled mode (capability class, action policy). */
  notes: string[];
}

/**
 * Derives run enablement from backend data only: the published revision, /v1/me permissions, activation validity
 * (status, expiry, stale reason, revision match) and capability classes. It never enables a mode on a guess.
 * The admission response (403, 409) remains authoritative.
 */
export function evaluateRunGate(mode: RunMode, g: GateInput): GateResult {
  const notes: string[] = [];
  if (!g.published) return { reason: "No published revision exists.", notes };
  if (!g.canCreateRun) return { reason: "Your role does not include run:create.", notes };
  const pubId = typeof g.published.id === "string" && g.published.id !== "" ? g.published.id : undefined;
  const parsed = g.activations.items.map(parseActivation);
  const valid = parsed.filter((p): p is ParsedActivation => !isInvalid(p));
  const mine = valid.filter((a) => a.contractRevisionId === pubId);
  // An invalid item that names another revision is irrelevant. One that names this revision, or none, is not.
  const malformed = parsed.filter(isInvalid).filter((p) => p.contractRevisionId === undefined || p.contractRevisionId === pubId);
  const writesOf = (a: ParsedActivation) => (a.capabilityIds ?? []).filter((c) => g.capabilities?.get(c) === "WRITE");

  if (mode === "live") {
    if (!g.canReadActivations) return { reason: "Your role cannot read activations, so live eligibility cannot be checked.", notes };
    if (g.activations.unavailable) return { reason: "Activations are UNAVAILABLE, so live eligibility is unknown.", notes };
    if (g.activations.truncated) return { reason: "The activation list is longer than one page, so activation state is unknown. Live runs stay disabled until it can be read in full.", notes };
    if (g.activations.pending) return { reason: "Activations are still loading.", notes };
    if (malformed.length > 0) return { reason: `Live eligibility is unknown: ${malformed[0]!.reason}. Live runs stay disabled until the server reports a valid activation.`, notes };
    if (mine.length === 0) {
      return {
        reason: g.activations.items.length > 0 ? "Activations exist only for other revisions of this workflow, not the published revision." : "No ACTIVE activation covers the published revision.",
        notes,
      };
    }
    const usable = mine.filter((a) => a.status === "ACTIVE" && a.staleReason === null && a.expiresAt > g.now);
    if (usable.length === 0) {
      const why = describeUnusable(mine, g.now);
      return { reason: `No ACTIVE activation covers the published revision. ${why}`, notes };
    }
    const scoped = usable.filter((a) => a.capabilityIds !== null);
    if (scoped.length === 0) return { reason: "The activation does not report its approved capability set, so its scope is unknown.", notes };
    const known = g.capabilities;
    // An activation is covered when its whole approved set is described by readable, valid capability descriptors.
    const covered = scoped.filter((a) => a.capabilityIds!.length === 0 || (known !== undefined && a.capabilityIds!.every((c) => known.has(c))));
    if (covered.length === 0) {
      if (!known) return { reason: "Capability classes (READ or WRITE) could not be read, so the activation scope is unknown.", notes };
      const missing = scoped[0]!.capabilityIds!.filter((c) => !known.has(c)).length;
      return { reason: `The activation includes ${missing} capability(ies) that are not available to you or no longer configured.`, notes };
    }
    const writes = new Set(covered.flatMap(writesOf));
    if (writes.size > 0) notes.push(`Includes ${writes.size} WRITE capability(ies). Each write action follows the approval policy and may wait for a decision.`);
  } else {
    const writes = new Set(mine.flatMap(writesOf));
    if (writes.size > 0) notes.push(`This workflow has ${writes.size} WRITE capability(ies). In ${mode.replace("_", " ")} mode the server refuses writes (MODE_FORBIDS_WRITE).`);
  }
  const policy = g.published.approval_policy;
  if (policy && typeof policy === "object" && !Array.isArray(policy) && Object.keys(policy).length > 0) notes.push("The published revision defines an approval policy.");
  return { reason: null, notes };
}

/**
 * Explains why no activation of the published revision is usable, naming every distinct state instead of the first item.
 * Multiple states are each named once.
 */
function describeUnusable(mine: ParsedActivation[], now: number): string {
  const states = new Map<string, string>(); // key -> sentence predicate
  for (const a of mine) {
    if (a.status === "STALE" || a.staleReason !== null) states.set("stale", "is STALE (a dependency changed). Republish it");
    else if (a.status === "EXPIRED" || (a.status === "ACTIVE" && a.expiresAt <= now)) states.set("expired", "has expired");
    else states.set(a.status, `is ${a.status}, not ACTIVE`);
  }
  const list = [...states.values()];
  return list.length === 1 ? `The activation ${list[0]}.` : `${mine.length} activations cover it and none is usable. One ${list.join(". Another ")}.`;
}
