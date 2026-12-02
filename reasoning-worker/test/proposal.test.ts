import { describe, expect, it } from "vitest";
import { parseModelProposal } from "../src/proposal.js";
import { validateProposalRequest } from "../src/validate.js";
import { requestBody, settings } from "./helpers.js";

const CAP = "33333333-3333-4333-8333-333333333333";
const ART = "44444444-4444-4444-8444-444444444444";

function req() {
  const b = requestBody();
  (b.context as { allowed_capabilities: unknown[] }).allowed_capabilities = [{ capability_id: CAP, capability_version: 2, name: "send_note", input_schema: { type: "object" } }];
  const v = validateProposalRequest(b, settings().limits);
  if (!v.ok) throw new Error(v.reason);
  return v.value;
}
const parse = (o: unknown) => parseModelProposal(typeof o === "string" ? o : JSON.stringify(o), req());

const action = (over: Record<string, unknown> = {}) => ({
  kind: "propose_action", capability_id: CAP, capability_version: 2, arguments: { a: 1 }, expected_resource_revision: null,
  desired_outcome: "note sent", justification: "because", evidence_refs: [{ artifact_id: ART }], ...over,
});

describe("model proposal validation (strict, additionalProperties false)", () => {
  it("accepts each of the four kinds and binds identity from the request, not from the model", () => {
    const r = parse(action());
    expect(r.ok).toBe(true);
    if (r.ok) {
      expect(r.proposal).toMatchObject({ schema_version: 1, kind: "propose_action", run_id: "11111111-1111-4111-8111-111111111111", step_id: "22222222-2222-4222-8222-222222222222", plan_revision: 1 });
      expect(r.proposal["proposal_id"]).toMatch(/^[0-9a-f-]{36}$/);
    }
    expect(parse({ kind: "clarify", question: "Which?", options: ["a", "b"], justification: "j" }).ok).toBe(true);
    expect(parse({ kind: "finish", summary: "done", claimed_outcomes: [{ assertion_id: "A-1" }], evidence_refs: [] }).ok).toBe(true);
    expect(parse({ kind: "replan", reason: "r", requested_changes: ["c"] }).ok).toBe(true);
  });

  it("rejects model-supplied identity fields, unknown fields and unknown kinds", () => {
    expect(parse(action({ run_id: "x" })).ok).toBe(false);
    expect(parse(action({ proposal_id: "x" })).ok).toBe(false);
    expect(parse(action({ extra: 1 })).ok).toBe(false);
    expect(parse({ kind: "execute", command: "rm" }).ok).toBe(false);
    expect(parse({ kind: "finish", summary: "d", claimed_outcomes: [{ assertion_id: "A", x: 1 }], evidence_refs: [] }).ok).toBe(false);
  });

  it("rejects a capability that is not allowed or has another version", () => {
    expect(parse(action({ capability_id: "55555555-5555-4555-8555-555555555555" })).ok).toBe(false);
    expect(parse(action({ capability_version: 3 })).ok).toBe(false);
  });

  it("enforces limits and types without coercion", () => {
    expect(parse(action({ justification: "" })).ok).toBe(false);
    expect(parse(action({ justification: "x".repeat(1001) })).ok).toBe(false);
    expect(parse(action({ capability_version: "2" })).ok).toBe(false);
    expect(parse(action({ arguments: [] })).ok).toBe(false);
    expect(parse(action({ evidence_refs: [{ artifact_id: "nope" }] })).ok).toBe(false);
    expect(parse({ kind: "clarify", question: "q", options: Array.from({ length: 11 }, () => "o"), justification: "j" }).ok).toBe(false);
  });

  it("accepts one JSON object, optionally in one code fence, and nothing else", () => {
    const body = JSON.stringify({ kind: "replan", reason: "r", requested_changes: [] });
    expect(parse("```json\n" + body + "\n```").ok).toBe(true);
    expect(parse("Sure! " + body).ok).toBe(false);
    expect(parse(body + " trailing").ok).toBe(false);
    expect(parse("[" + body + "]").ok).toBe(false);
    expect(parse("").ok).toBe(false);
    expect(parse("{not json}").ok).toBe(false);
  });

  it("does not echo model-controlled values in the rejection reason", () => {
    const r = parse(action({ "attacker-key": 1 }));
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).not.toContain("attacker-key");
  });
});
