/**
 * Strict parsers for activations and capability descriptors.
 *
 * contracts/openapi.json declares Activation and Capability as empty skeletons (x-relayforge-skeleton), so the
 * authoritative shape is docs/API_CONTRACTS.md API-070/071 and docs/DATA_MODEL.md DATA-T47/T48. Nothing here
 * falls back to a looser field or invents a default: a value that does not match is reported as invalid and the
 * caller must treat live eligibility as unknown.
 */
export type ActivationStatus = "ACTIVE" | "STALE" | "REVOKED" | "EXPIRED";
export type EffectClass = "READ" | "WRITE";

export interface ParsedActivation {
  id: string;
  contractRevisionId: string;
  status: ActivationStatus;
  /** Epoch milliseconds. */
  expiresAt: number;
  staleReason: string | null;
  /** The approved capability set (DATA-T48), or null when the response does not carry it (scope unknown). */
  capabilityIds: string[] | null;
}

export interface InvalidActivation {
  invalid: true;
  reason: string;
  /** contract_revision_id when it is a string, so the caller can tell whether the item concerns a revision. */
  contractRevisionId: string | undefined;
}

const STATUSES: readonly string[] = ["ACTIVE", "STALE", "REVOKED", "EXPIRED"];
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const nonEmpty = (v: unknown): v is string => typeof v === "string" && v !== "";

export function parseActivation(raw: unknown): ParsedActivation | InvalidActivation {
  const rev = isObj(raw) && nonEmpty(raw.contract_revision_id) ? raw.contract_revision_id : undefined;
  const bad = (reason: string): InvalidActivation => ({ invalid: true, reason, contractRevisionId: rev });
  if (!isObj(raw)) return bad("an activation is not an object");
  if (!nonEmpty(raw.id)) return bad("an activation has no id");
  if (!rev) return bad("an activation has no contract_revision_id");
  const st = raw.effective_status;
  if (typeof st !== "string" || !STATUSES.includes(st)) return bad(`an activation reports an unknown effective_status (${typeof st === "string" ? st.slice(0, 40) : "missing"})`);
  if (typeof raw.expires_at !== "string" || Number.isNaN(Date.parse(raw.expires_at))) return bad("an activation has no valid expires_at");
  const stale = raw.stale_reason;
  if (stale !== null && stale !== undefined && typeof stale !== "string") return bad("an activation has an invalid stale_reason");
  let capabilityIds: string[] | null = null;
  if (raw.capability_ids !== undefined) {
    if (!Array.isArray(raw.capability_ids) || !raw.capability_ids.every((c) => typeof c === "string" && c !== "")) return bad("an activation has an invalid capability_ids list");
    capabilityIds = raw.capability_ids as string[];
  }
  return { id: raw.id, contractRevisionId: rev, status: st as ActivationStatus, expiresAt: Date.parse(raw.expires_at), staleReason: typeof stale === "string" && stale !== "" ? stale : null, capabilityIds };
}

export const isInvalid = (p: ParsedActivation | InvalidActivation): p is InvalidActivation => "invalid" in p;

/**
 * Parses capability descriptors into id to effect class. Returns undefined when any descriptor is malformed
 * (effect_class must be exactly READ or WRITE), so the whole map is treated as unknown.
 */
export function parseCapabilities(items: unknown): Map<string, EffectClass> | undefined {
  if (!Array.isArray(items)) return undefined;
  const out = new Map<string, EffectClass>();
  for (const c of items) {
    if (!isObj(c) || !nonEmpty(c.id) || (c.effect_class !== "READ" && c.effect_class !== "WRITE")) return undefined;
    out.set(c.id, c.effect_class);
  }
  return out;
}
