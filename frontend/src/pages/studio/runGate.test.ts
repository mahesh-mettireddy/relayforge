import { describe, expect, it } from "vitest";
import { parseActivation, parseCapabilities } from "./activationDto";
import { evaluateRunGate, type GateInput } from "./runGate";

const NOW = Date.parse("2030-01-01T00:00:00Z");
const act = (o: Record<string, unknown> = {}) => ({ id: "a", effective_status: "ACTIVE", contract_revision_id: "rev-p", expires_at: "2031-01-01T00:00:00Z", stale_reason: null, capability_ids: ["w1"], ...o });
const omit = (k: string) => {
  const a: Record<string, unknown> = act();
  delete a[k];
  return a;
};
const base: GateInput = {
  published: { id: "rev-p" },
  canCreateRun: true,
  canReadActivations: true,
  activations: { unavailable: false, pending: false, items: [act()] },
  capabilities: new Map([["w1", "WRITE"]]),
  now: NOW,
};
const withActs = (items: unknown[], extra: Partial<GateInput> = {}): GateInput => ({ ...base, ...extra, activations: { ...base.activations, items: items as Record<string, unknown>[] } });
const live = (g: GateInput) => evaluateRunGate("live", g);

describe("run gate", () => {
  it("enables live with a valid activation and notes the WRITE capability class", () => {
    const r = live(base);
    expect(r.reason).toBeNull();
    expect(r.notes.join(" ")).toMatch(/WRITE/);
  });

  it("disables on missing permission, missing revision, mismatch, stale, expired and unknown capability", () => {
    expect(evaluateRunGate("dry_run", { ...base, canCreateRun: false }).reason).toMatch(/run:create/);
    expect(evaluateRunGate("dry_run", { ...base, published: undefined }).reason).toMatch(/No published/);
    expect(live(withActs([act({ contract_revision_id: "other" })])).reason).toMatch(/other revisions/);
    expect(live(withActs([act({ effective_status: "STALE" })])).reason).toMatch(/STALE/);
    expect(live(withActs([act({ stale_reason: "prompt changed" })])).reason).toMatch(/STALE/);
    expect(live(withActs([act({ expires_at: "2020-01-01T00:00:00Z" })])).reason).toMatch(/expired/);
    expect(live({ ...base, capabilities: new Map() }).reason).toMatch(/not available/);
  });

  it("explains REVOKED and EXPIRED activations", () => {
    expect(live(withActs([act({ effective_status: "REVOKED" })])).reason).toMatch(/is REVOKED, not ACTIVE/);
    expect(live(withActs([act({ effective_status: "EXPIRED" })])).reason).toMatch(/expired/);
  });

  it("names every unusable state, not only the first activation", () => {
    const r = live(withActs([act({ id: "a1", effective_status: "REVOKED" }), act({ id: "a2", expires_at: "2020-01-01T00:00:00Z" })])).reason;
    expect(r).toMatch(/is REVOKED, not ACTIVE/);
    expect(r).toMatch(/has expired/);
  });

  it("warns that write capabilities are refused in dry run", () => {
    expect(evaluateRunGate("dry_run", base).notes.join(" ")).toMatch(/MODE_FORBIDS_WRITE/);
  });

  it("treats a truncated activation list as unknown and disables live with a reason", () => {
    const r = live({ ...base, activations: { ...base.activations, truncated: true } });
    expect(r.reason).toMatch(/longer than one page.*unknown/);
    expect(evaluateRunGate("dry_run", { ...base, activations: { ...base.activations, truncated: true } }).reason).toBeNull();
  });

  it("is pure: the same input at a later injected time flips from eligible to expired", () => {
    const g = withActs([act({ expires_at: "2030-01-01T00:00:10Z" })]);
    expect(live({ ...g, now: NOW }).reason).toBeNull();
    expect(live({ ...g, now: Date.parse("2030-01-01T00:00:10Z") }).reason).toMatch(/expired/);
  });
});

describe("strict activation handling (A)", () => {
  it.each([
    ["no effective_status (status is not a fallback)", { ...omit("effective_status"), status: "ACTIVE" }],
    ["unknown effective_status", act({ effective_status: "UNKNOWN" })],
    ["lowercase effective_status", act({ effective_status: "active" })],
    ["no expires_at", omit("expires_at")],
    ["unparseable expires_at", act({ expires_at: "soon" })],
    ["numeric stale_reason", act({ stale_reason: 3 })],
    ["non-string capability id", act({ capability_ids: [1] })],
    ["capability_ids that is not an array", act({ capability_ids: "w1" })],
    ["no id", omit("id")],
    ["not an object", "ACTIVE"],
  ])("disables live for %s with an explicit reason", (_n, item) => {
    const r = live(withActs([item], { capabilities: new Map([["w1", "WRITE"]]) }));
    expect(r.reason).toMatch(/Live eligibility is unknown/);
  });

  it("lets one malformed activation for the published revision block live even when another is valid", () => {
    expect(live(withActs([act(), act({ id: "b", effective_status: "BOGUS" })])).reason).toMatch(/unknown effective_status/);
  });

  it("ignores a malformed activation that names another revision", () => {
    expect(live(withActs([act(), act({ id: "b", contract_revision_id: "other", effective_status: "BOGUS" })])).reason).toBeNull();
  });

  it("disables live when the activation does not report its capability set", () => {
    expect(live(withActs([omit("capability_ids")])).reason).toMatch(/scope is unknown/);
  });

  it("disables live when capability classes are unknown, but allows an empty approved set", () => {
    expect(live({ ...base, capabilities: undefined }).reason).toMatch(/could not be read/);
    expect(live(withActs([act({ capability_ids: [] })], { capabilities: undefined })).reason).toBeNull();
  });

  it("parses the documented shape and rejects deviations", () => {
    expect(parseActivation(act())).toMatchObject({ id: "a", status: "ACTIVE", staleReason: null, capabilityIds: ["w1"] });
    expect(parseActivation(act({ stale_reason: undefined }))).toMatchObject({ staleReason: null });
    expect(parseActivation(omit("capability_ids"))).toMatchObject({ capabilityIds: null });
    expect(parseActivation(omit("effective_status"))).toMatchObject({ invalid: true });
  });

  it("treats the whole capability map as unknown when any descriptor is malformed", () => {
    expect(parseCapabilities([{ id: "a", effect_class: "READ" }, { id: "b", effect_class: "WRITE" }])).toEqual(new Map([["a", "READ"], ["b", "WRITE"]]));
    expect(parseCapabilities([{ id: "a", effect_class: "READ" }, { id: "b", effect_class: "write" }])).toBeUndefined();
    expect(parseCapabilities([{ id: "a", effect_class: "SIDE_EFFECT" }])).toBeUndefined();
    expect(parseCapabilities([{ id: 7, effect_class: "READ" }])).toBeUndefined();
    expect(parseCapabilities([{ id: "a" }])).toBeUndefined();
    expect(parseCapabilities({})).toBeUndefined();
  });
});
