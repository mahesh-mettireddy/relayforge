import { randomUUID } from "node:crypto";
import type { ProposalRequest } from "./validate.js";

/**
 * Strict validation of the model's answer (AGENT_HARNESS section 6, API-G-02 Proposal schema).
 *
 * The model returns only the fields it decides: `kind` and the kind's payload. The gateway binds the identity fields
 * (`schema_version`, `run_id`, `plan_revision`, `step_id`) from the validated request and assigns a fresh `proposal_id`,
 * so the model cannot name another run or step. Every object rejects unknown fields (additionalProperties false).
 * Nothing is repaired, defaulted or coerced. The trusted Python side validates again and is the authority.
 */
export type Proposal = Record<string, unknown> & { kind: "propose_action" | "clarify" | "finish" | "replan" };
export type ProposalParse = { ok: true; proposal: Proposal } | { ok: false; reason: string };

class Bad extends Error {}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function obj(v: unknown, keys: readonly string[], required: readonly string[], where: string): Record<string, unknown> {
  if (typeof v !== "object" || v === null || Array.isArray(v)) throw new Bad(`${where}: object expected`);
  const o = v as Record<string, unknown>;
  for (const k of Object.keys(o)) if (!keys.includes(k)) throw new Bad(`${where}: unexpected field`);
  for (const k of required) if (!(k in o)) throw new Bad(`${where}: missing field ${k}`);
  return o;
}
const text = (v: unknown, min: number, max: number, where: string): string => {
  if (typeof v !== "string" || v.length < min || v.length > max) throw new Bad(`${where}: invalid`);
  return v;
};
const uuid = (v: unknown, where: string): string => {
  if (typeof v !== "string" || !UUID.test(v)) throw new Bad(`${where}: invalid`);
  return v;
};
function list<T>(v: unknown, max: number, where: string, item: (x: unknown, i: number) => T): T[] {
  if (!Array.isArray(v) || v.length > max) throw new Bad(`${where}: invalid`);
  return v.map((x, i) => item(x, i));
}
const evidence = (v: unknown) =>
  list(v, 20, "evidence_refs", (x) => {
    const o = obj(x, ["artifact_id", "locator", "revision"], ["artifact_id"], "evidence_ref");
    const out: Record<string, unknown> = { artifact_id: uuid(o["artifact_id"], "artifact_id") };
    if ("locator" in o) out["locator"] = o["locator"] === null ? null : text(o["locator"], 0, 200, "locator");
    if ("revision" in o) {
      const r = o["revision"];
      if (r !== null && (typeof r !== "number" || !Number.isInteger(r) || r < 1)) throw new Bad("revision: invalid");
      out["revision"] = r;
    }
    return out;
  });

/** Accepts one JSON object, optionally wrapped in a single Markdown code fence. Anything else is rejected. */
export function extractJsonObject(raw: string): unknown {
  let t = raw.trim();
  const fence = /^```(?:json)?\s*\n([\s\S]*?)\n```$/.exec(t);
  if (fence) t = fence[1]!.trim();
  if (!t.startsWith("{") || !t.endsWith("}")) throw new Bad("output: not a single JSON object");
  try {
    return JSON.parse(t);
  } catch {
    throw new Bad("output: not valid JSON");
  }
}

export function parseModelProposal(raw: string, req: ProposalRequest): ProposalParse {
  try {
    const top = extractJsonObject(raw);
    if (typeof top !== "object" || top === null || Array.isArray(top)) throw new Bad("output: object expected");
    const kind = (top as Record<string, unknown>)["kind"];
    const ids = {
      schema_version: 1,
      kind,
      proposal_id: randomUUID(),
      run_id: req.correlation.run_id,
      plan_revision: req.correlation.plan_revision,
      step_id: req.correlation.step_id,
    };
    if (!UUID.test(ids.run_id) || !UUID.test(ids.step_id)) throw new Bad("correlation: ids are not UUIDs");
    let body: Record<string, unknown>;
    switch (kind) {
      case "propose_action": {
        const f = ["kind", "capability_id", "capability_version", "arguments", "expected_resource_revision", "desired_outcome", "justification", "evidence_refs"];
        const o = obj(top, f, f, "propose_action");
        const capId = uuid(o["capability_id"], "capability_id");
        const ver = o["capability_version"];
        const cap = req.context.allowed_capabilities.find((c) => c.capability_id === capId);
        if (!cap) throw new Bad("capability_id: not in the allowed set");
        if (ver !== cap.capability_version) throw new Bad("capability_version: not the allowed version");
        const args = o["arguments"];
        if (typeof args !== "object" || args === null || Array.isArray(args) || Object.keys(args).length > 50) throw new Bad("arguments: invalid");
        const rev = o["expected_resource_revision"];
        body = {
          capability_id: capId,
          capability_version: ver,
          arguments: args,
          expected_resource_revision: rev === null ? null : text(rev, 0, 200, "expected_resource_revision"),
          desired_outcome: text(o["desired_outcome"], 1, 1000, "desired_outcome"),
          justification: text(o["justification"], 1, 1000, "justification"),
          evidence_refs: evidence(o["evidence_refs"]),
        };
        break;
      }
      case "clarify": {
        const f = ["kind", "question", "options", "justification"];
        const o = obj(top, f, f, "clarify");
        body = {
          question: text(o["question"], 1, 1000, "question"),
          options: list(o["options"], 10, "options", (x) => text(x, 1, 200, "option")),
          justification: text(o["justification"], 1, 1000, "justification"),
        };
        break;
      }
      case "finish": {
        const f = ["kind", "summary", "claimed_outcomes", "evidence_refs"];
        const o = obj(top, f, f, "finish");
        body = {
          summary: text(o["summary"], 1, 2000, "summary"),
          claimed_outcomes: list(o["claimed_outcomes"], 50, "claimed_outcomes", (x) => {
            const c = obj(x, ["assertion_id"], ["assertion_id"], "claimed_outcome");
            return { assertion_id: text(c["assertion_id"], 1, 100, "assertion_id") };
          }),
          evidence_refs: evidence(o["evidence_refs"]),
        };
        break;
      }
      case "replan": {
        const f = ["kind", "reason", "requested_changes"];
        const o = obj(top, f, f, "replan");
        body = {
          reason: text(o["reason"], 1, 1000, "reason"),
          requested_changes: list(o["requested_changes"], 10, "requested_changes", (x) => text(x, 1, 300, "requested_change")),
        };
        break;
      }
      default:
        throw new Bad("kind: unsupported");
    }
    return { ok: true, proposal: { ...ids, ...body } as Proposal };
  } catch (e) {
    if (e instanceof Bad) return { ok: false, reason: e.message };
    throw e;
  }
}
