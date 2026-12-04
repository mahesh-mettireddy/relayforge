import { describe, expect, it } from "vitest";
import { GATED_REGISTRY, KNOWN_L1_GAPS, liveGuardFailures, MIN_PASSES, type LiveTally } from "../../e2e/support/liveGuard";
import { gateReason, parseGateOutput, type WriteGateState } from "../../e2e/support/writeGate";

const CLOSED: WriteGateState = { open: false, reasons: ["T09: no evidence row"] };
const OPEN: WriteGateState = { open: true, reasons: [] };
const UNKNOWN: WriteGateState = { open: null, reasons: ["the gate checker could not run"] };

const t = (
  file: string, passed: number, reasons: string[], extra: Partial<LiveTally> = {},
): LiveTally => ({
  file,
  passed,
  total: passed + reasons.length + (extra.gated?.length ?? 0),
  skipped: reasons.map((reason, i) => ({ title: `t${i}`, reason, tier: "L1" as const })),
  ...extra,
});
const gated = (n: number) => Array.from({ length: n }, (_, i) => ({ title: `l2-${i}`, reason: "GATED (TASK-37, L2)" }));
const REG = new Set(["a.spec.ts::l2-0", "a.spec.ts::l2-1", "auth.config.spec.ts::l2-0"]);

describe("liveGuardFailures", () => {
  it("passes when every spec file has a pass and nothing skipped", () => {
    expect(liveGuardFailures([t("a.spec.ts", 2, []), t("b.spec.ts", 1, [])], {}, CLOSED, {})).toEqual([]);
  });
  it("fails when nothing passed", () => {
    const f = liveGuardFailures([t("a.spec.ts", 0, ["no data"])], {}, CLOSED, {});
    expect(f.some((m) => m.includes("zero stack-auth tests passed"))).toBe(true);
    expect(f.some((m) => m.includes("no passing test"))).toBe(true);
  });
  it("fails when one spec file only skipped even though another passed", () => {
    const f = liveGuardFailures([t("a.spec.ts", 5, []), t("b.spec.ts", 0, ["no data"])], {}, CLOSED, {});
    expect(f.some((m) => m.includes("b.spec.ts: no passing test"))).toBe(true);
  });
  it("fails any L1 skip, even one with a stated reason and fewer skips than passes", () => {
    const f = liveGuardFailures([t("auth.runs.spec.ts", 9, ["no data"])], MIN_PASSES, CLOSED, {});
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("L1 spec");
  });
  it("fails a journey spec under its declared minimum", () => {
    const f = liveGuardFailures([t("a.spec.ts", 2, [])], { "a.spec.ts": 3 }, CLOSED, {});
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("declared minimum is 3");
  });
  it("declares floors that count only L1 specs", () => {
    expect(MIN_PASSES["auth.runs.spec.ts"]).toBeGreaterThanOrEqual(9);
  });
  it("fails on a skip without a reason", () => {
    expect(liveGuardFailures([t("a.spec.ts", 1, [""])], {}, CLOSED, {}).length).toBeGreaterThan(0);
  });
  it("reports a named L1 gap without failing, and fails an unnamed one", () => {
    const named = { "a.spec.ts::needs a login": "no login credential in the stack" };
    const gap = { ...t("a.spec.ts", 5, []), skipped: [{ title: "needs a login", reason: "needs a login", tier: "L1" as const }] };
    expect(liveGuardFailures([gap], {}, CLOSED, named)).toEqual([]);
    expect(liveGuardFailures([gap], {}, CLOSED, {})).toHaveLength(1);
  });
  it("keeps no named L1 gap: every L1 precondition is seeded", () => {
    expect(KNOWN_L1_GAPS).toEqual({});
  });
});

describe("tier-aware gating (ADR-22)", () => {
  it("accepts GATED L2 specs while the gate is closed and they are not counted as passes", () => {
    const tally = t("auth.config.spec.ts", 5, [], { gated: gated(1) });
    expect(liveGuardFailures([tally], MIN_PASSES, CLOSED, {}, REG)).toEqual([]);
    expect(liveGuardFailures([{ ...tally, passed: 4 }], MIN_PASSES, CLOSED, {}, REG).join()).toContain("declared minimum is 5");
  });
  it("FAILS GATED L2 specs when the gate is open", () => {
    const f = liveGuardFailures([t("auth.config.spec.ts", 5, [], { gated: gated(1) })], MIN_PASSES, OPEN, {}, REG);
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("GATED but the write gate is OPEN");
  });
  it("FAILS GATED L2 specs when the gate state cannot be read", () => {
    const f = liveGuardFailures([t("a.spec.ts", 4, [], { gated: gated(2) })], {}, UNKNOWN, {}, REG);
    expect(f).toHaveLength(2);
    expect(f[0]).toContain("unreadable");
  });
  it("FAILS an L2 spec that skipped without the GATED mark, with the gate closed or open", () => {
    const l2Skip = { ...t("a.spec.ts", 3, []), skipped: [{ title: "approve", reason: "no approval", tier: "L2" as const }] };
    expect(liveGuardFailures([l2Skip], {}, CLOSED, {})[0]).toContain("L2 spec");
    expect(liveGuardFailures([l2Skip], {}, OPEN, {})[0]).toContain("L2 spec");
  });
  it("FAILS an L2 spec that failed when the gate is open, and names it", () => {
    const failed = t("a.spec.ts", 3, [], { failed: [{ title: "activations", tier: "L2" }] });
    expect(liveGuardFailures([failed], {}, OPEN, {}).join()).toContain("failed with the write gate OPEN");
    expect(liveGuardFailures([failed], {}, CLOSED, {})).toEqual([]);
  });
  it("N-01: a GATED mark on a test outside the registry fails with the gate closed", () => {
    const hidden = t("auth.a11y.spec.ts", 1, [], { gated: [{ title: "mission control has no axe violations", reason: "GATED (TASK-x, L2)" }] });
    const f = liveGuardFailures([hidden], {}, CLOSED, {}, REG);
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("not in e2e/support/tiers.json");
  });
  it("N-01: the committed registry names exactly the seven L2 specs, by file and title", () => {
    expect(GATED_REGISTRY.size).toBe(7);
    expect(GATED_REGISTRY.has("auth.config.spec.ts::activations: Governance shows api_070 records and never invents a validity")).toBe(true);
    expect([...GATED_REGISTRY].some((k) => k.startsWith("auth.a11y.spec.ts"))).toBe(false);
  });
  it("N-02: a flaky test (failed, then passed on retry) fails the run, L1 or L2", () => {
    const flaky = t("a.spec.ts", 3, [], { flaky: [{ title: "x", tier: "L1" }] });
    const f = liveGuardFailures([flaky], {}, CLOSED, {}, REG);
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("FLAKY");
  });
  it("does not soften an L1 failure by tier", () => {
    const failed = t("a.spec.ts", 3, [], { failed: [{ title: "x", tier: "L1" }] });
    expect(liveGuardFailures([failed], {}, OPEN, {})).toEqual([]);
  });
});

describe("write gate reader", () => {
  it("reads the checker output, closed and open", () => {
    const closed = parseGateOutput("write capability gate: CLOSED; verified []\n  T09: no evidence row\n  T12: no evidence row\n");
    expect(closed).toEqual({ open: false, reasons: ["T09: no evidence row", "T12: no evidence row"] });
    expect(parseGateOutput("write capability gate: OPEN; verified ['T09']\n").open).toBe(true);
  });
  it("treats unrecognised output as unknown, never closed", () => {
    expect(parseGateOutput("Traceback ...").open).toBeNull();
  });
  it("words a GATED reason with the state and the evidence, never as a success", () => {
    const reason = gateReason("TASK-37", CLOSED);
    expect(reason).toMatch(/^GATED/);
    expect(reason).toContain("CLOSED");
    expect(reason).toContain("T09");
  });
});
