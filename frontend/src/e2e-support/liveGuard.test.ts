import { describe, expect, it } from "vitest";
import { liveGuardFailures, MIN_PASSES, type LiveTally } from "../../e2e/support/liveGuard";

const t = (file: string, passed: number, reasons: string[], total = passed + reasons.length): LiveTally => ({
  file,
  passed,
  total,
  skipped: reasons.map((reason, i) => ({ title: `t${i}`, reason })),
});

describe("liveGuardFailures", () => {
  it("passes when every spec file has a pass and every skip states a precondition", () => {
    expect(liveGuardFailures([t("a.spec.ts", 2, ["no data"]), t("b.spec.ts", 1, [])])).toEqual([]);
  });
  it("fails when nothing passed", () => {
    const f = liveGuardFailures([t("a.spec.ts", 0, ["no data"])]);
    expect(f.some((m) => m.includes("zero stack-auth tests passed"))).toBe(true);
    expect(f.some((m) => m.includes("no passing test"))).toBe(true);
  });
  it("fails when one spec file only skipped even though another passed", () => {
    const f = liveGuardFailures([t("a.spec.ts", 5, []), t("b.spec.ts", 0, ["no data"])]);
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("b.spec.ts");
  });
  it("fails a file with one pass and many reasoned skips (the 1 of 14 case)", () => {
    const f = liveGuardFailures([t("auth.runs.spec.ts", 1, Array<string>(13).fill("no data"))]);
    expect(f.some((m) => m.includes("exceeds"))).toBe(true);
    expect(f.some((m) => m.includes("declared minimum"))).toBe(true);
  });
  it("allows as many skips as passes", () => {
    expect(liveGuardFailures([t("x.spec.ts", 2, ["no data", "no data"])])).toEqual([]);
  });
  it("fails a journey spec under its declared minimum even when skips do not exceed passes", () => {
    const f = liveGuardFailures([t("a.spec.ts", 2, [])], { "a.spec.ts": 3 });
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("declared minimum is 3");
  });
  it("declares floors for the journey specs", () => {
    expect(MIN_PASSES["auth.runs.spec.ts"]).toBeGreaterThanOrEqual(7);
  });
  it("fails on a skip without a reason", () => {
    expect(liveGuardFailures([t("a.spec.ts", 1, [""])])).toHaveLength(1);
  });
});
