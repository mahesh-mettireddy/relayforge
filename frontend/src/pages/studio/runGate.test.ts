import { describe, expect, it } from "vitest";
import { evaluateRunGate, type GateInput } from "./runGate";

const base: GateInput = {
  published: { id: "rev-p" },
  canCreateRun: true,
  canReadActivations: true,
  activations: { unavailable: false, pending: false, items: [{ id: "a", effective_status: "ACTIVE", contract_revision_id: "rev-p", capability_ids: ["w1"] }] },
  capabilities: new Map([["w1", "WRITE"]]),
  now: Date.parse("2030-01-01T00:00:00Z"),
};

describe("run gate", () => {
  it("enables live with a valid activation and notes the WRITE capability class", () => {
    const r = evaluateRunGate("live", base);
    expect(r.reason).toBeNull();
    expect(r.notes.join(" ")).toMatch(/WRITE/);
  });
  it("disables on missing permission, missing revision, mismatch, stale, expired and unknown capability", () => {
    expect(evaluateRunGate("dry_run", { ...base, canCreateRun: false }).reason).toMatch(/run:create/);
    expect(evaluateRunGate("dry_run", { ...base, published: undefined }).reason).toMatch(/No published/);
    expect(evaluateRunGate("live", { ...base, activations: { ...base.activations, items: [{ id: "a", effective_status: "ACTIVE", contract_revision_id: "other" }] } }).reason).toMatch(/other revisions/);
    expect(evaluateRunGate("live", { ...base, activations: { ...base.activations, items: [{ id: "a", effective_status: "STALE", contract_revision_id: "rev-p" }] } }).reason).toMatch(/STALE/);
    expect(evaluateRunGate("live", { ...base, activations: { ...base.activations, items: [{ id: "a", status: "ACTIVE", expires_at: "2020-01-01T00:00:00Z", contract_revision_id: "rev-p" }] } }).reason).toMatch(/expired/);
    expect(evaluateRunGate("live", { ...base, capabilities: new Map() }).reason).toMatch(/not available/);
  });
  it("warns that write capabilities are refused in dry run", () => {
    expect(evaluateRunGate("dry_run", base).notes.join(" ")).toMatch(/MODE_FORBIDS_WRITE/);
  });
  it("treats a truncated activation list as unknown and disables live with a reason", () => {
    const r = evaluateRunGate("live", { ...base, activations: { ...base.activations, truncated: true } });
    expect(r.reason).toMatch(/longer than one page.*unknown/);
    expect(evaluateRunGate("dry_run", { ...base, activations: { ...base.activations, truncated: true } }).reason).toBeNull();
  });
});
