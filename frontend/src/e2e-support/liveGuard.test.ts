import { describe, expect, it } from "vitest";
import { liveGuardFailures, type LiveTally } from "../../e2e/support/liveGuard";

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
    expect(liveGuardFailures([t("a.spec.ts", 0, ["no data"])]).length).toBeGreaterThan(0);
  });
  it("fails when one spec file only skipped even though another passed", () => {
    const f = liveGuardFailures([t("a.spec.ts", 5, []), t("b.spec.ts", 0, ["no data"])]);
    expect(f).toHaveLength(1);
    expect(f[0]).toContain("b.spec.ts");
  });
  it("fails on a skip without a reason", () => {
    expect(liveGuardFailures([t("a.spec.ts", 1, [""])])).toHaveLength(1);
  });
});
