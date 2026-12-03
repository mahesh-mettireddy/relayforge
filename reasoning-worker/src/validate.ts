export type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

export interface ProposalRequest {
  request_id: string;
  correlation: { run_id: string; step_id: string; plan_revision: number; trace_id: string | null };
  schema_id: "relayforge.proposal";
  schema_version: 1;
  model_profile: { profile_id: string; fingerprint: string };
  context: {
    envelope_id: string;
    envelope_hash: string;
    dependency_vector_hash: string;
    destination_class: "PUBLIC" | "INTERNAL" | "CONFIDENTIAL" | "RESTRICTED";
    allowed_capabilities: { capability_id: string; capability_version: number; name: string; input_schema: Json }[];
    sections: { kind: string; untrusted: boolean; text: string }[];
  };
  budget: { max_input_tokens: number; max_output_tokens: number; deadline_ms: number };
}

export type Validation = { ok: true; value: ProposalRequest } | { ok: false; reason: string };

const ID = /^[A-Za-z0-9_-]{1,64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const TRACE = /^[0-9a-f]{32}$/;
const SECTION_KINDS = new Set(["TRUSTED_INSTRUCTIONS", "TASK_STATE", "TOOL_SCHEMAS", "EVIDENCE", "HISTORY"]);
const CLASSES = new Set(["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]);

export interface Limits {
  maxCapabilities: number;
  maxSections: number;
  maxSectionChars: number;
  maxAggregateChars: number;
}

class Bad extends Error {}

function obj(v: unknown, keys: string[], where: string): Record<string, unknown> {
  if (typeof v !== "object" || v === null || Array.isArray(v)) throw new Bad(`${where}: object expected`);
  const o = v as Record<string, unknown>;
  for (const k of Object.keys(o)) if (!keys.includes(k)) throw new Bad(`${where}: unexpected field`);
  for (const k of keys) if (!(k in o)) throw new Bad(`${where}: missing field ${k}`);
  return o;
}
const str = (v: unknown, re: RegExp, where: string): string => {
  if (typeof v !== "string" || !re.test(v)) throw new Bad(`${where}: invalid`);
  return v;
};
const int = (v: unknown, min: number, max: number, where: string): number => {
  if (typeof v !== "number" || !Number.isInteger(v) || v < min || v > max) throw new Bad(`${where}: invalid`);
  return v;
};

/** Strict validation. Extra fields are rejected and nothing is coerced (API-G-03). */
export function validateProposalRequest(input: unknown, limits: Limits): Validation {
  try {
    const r = obj(input, ["request_id", "correlation", "schema_id", "schema_version", "model_profile", "context", "budget"], "request");
    const cor = obj(r["correlation"], ["run_id", "step_id", "plan_revision", "trace_id"], "correlation");
    const prof = obj(r["model_profile"], ["profile_id", "fingerprint"], "model_profile");
    const ctx = obj(r["context"], ["envelope_id", "envelope_hash", "dependency_vector_hash", "destination_class", "allowed_capabilities", "sections"], "context");
    const bud = obj(r["budget"], ["max_input_tokens", "max_output_tokens", "deadline_ms"], "budget");
    if (r["schema_id"] !== "relayforge.proposal" || r["schema_version"] !== 1) throw new Bad("schema: unsupported");
    const cls = ctx["destination_class"];
    if (typeof cls !== "string" || !CLASSES.has(cls)) throw new Bad("destination_class: invalid");
    const caps = ctx["allowed_capabilities"];
    const secs = ctx["sections"];
    if (!Array.isArray(caps) || caps.length > limits.maxCapabilities) throw new Bad("allowed_capabilities: invalid");
    if (!Array.isArray(secs) || secs.length === 0 || secs.length > limits.maxSections) throw new Bad("sections: invalid");
    const capabilities = caps.map((c, i) => {
      const o = obj(c, ["capability_id", "capability_version", "name", "input_schema"], `capability[${i}]`);
      return {
        capability_id: str(o["capability_id"], ID, "capability_id"),
        capability_version: int(o["capability_version"], 1, 1_000_000, "capability_version"),
        name: str(o["name"], /^[A-Za-z0-9_.-]{1,128}$/, "name"),
        input_schema: o["input_schema"] as Json,
      };
    });
    const sections = secs.map((s, i) => {
      const o = obj(s, ["kind", "untrusted", "text"], `section[${i}]`);
      const kind = o["kind"];
      if (typeof kind !== "string" || !SECTION_KINDS.has(kind)) throw new Bad(`section[${i}].kind: invalid`);
      if (typeof o["untrusted"] !== "boolean") throw new Bad(`section[${i}].untrusted: invalid`);
      const text = o["text"];
      if (typeof text !== "string" || text.length > limits.maxSectionChars) throw new Bad(`section[${i}].text: invalid`);
      return { kind, untrusted: o["untrusted"], text };
    });
    const aggregate = sections.reduce((n, s) => n + s.text.length, 0);
    if (aggregate > limits.maxAggregateChars) throw new Bad("sections: aggregate too large");
    const trace = cor["trace_id"];
    if (trace !== null) str(trace, TRACE, "trace_id");
    return {
      ok: true,
      value: {
        request_id: str(r["request_id"], ID, "request_id"),
        correlation: {
          run_id: str(cor["run_id"], UUID, "run_id"),
          step_id: str(cor["step_id"], UUID, "step_id"),
          plan_revision: int(cor["plan_revision"], 1, 1_000_000, "plan_revision"),
          trace_id: trace as string | null,
        },
        schema_id: "relayforge.proposal",
        schema_version: 1,
        model_profile: { profile_id: str(prof["profile_id"], ID, "profile_id"), fingerprint: str(prof["fingerprint"], HEX64, "fingerprint") },
        context: {
          envelope_id: str(ctx["envelope_id"], ID, "envelope_id"),
          envelope_hash: str(ctx["envelope_hash"], HEX64, "envelope_hash"),
          dependency_vector_hash: str(ctx["dependency_vector_hash"], HEX64, "dependency_vector_hash"),
          destination_class: cls as ProposalRequest["context"]["destination_class"],
          allowed_capabilities: capabilities,
          sections,
        },
        budget: {
          max_input_tokens: int(bud["max_input_tokens"], 1, 2_000_000, "max_input_tokens"),
          max_output_tokens: int(bud["max_output_tokens"], 1, 200_000, "max_output_tokens"),
          deadline_ms: int(bud["deadline_ms"], 1, 600_000, "deadline_ms"),
        },
      },
    };
  } catch (e) {
    if (e instanceof Bad) return { ok: false, reason: e.message };
    throw e;
  }
}
