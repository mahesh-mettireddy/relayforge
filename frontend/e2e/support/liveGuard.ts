import type { FullResult, Reporter, TestCase, TestResult } from "@playwright/test/reporter";

export interface LiveTally {
  file: string;
  passed: number;
  skipped: { title: string; reason: string }[];
  total: number;
}

// Pure verdict so the rules are unit tested (src/e2e-support/liveGuard.test.ts). Returns the failure messages.
//  - every spec file (one per menu area) needs at least one passing test, so one pass elsewhere cannot cover it
//  - a skip with no stated reason is not an explicit precondition and fails the run
export function liveGuardFailures(tallies: LiveTally[]): string[] {
  const out: string[] = [];
  if (tallies.reduce((n, t) => n + t.passed, 0) === 0) out.push("zero stack-auth tests passed. Skips are not acceptance evidence.");
  for (const t of tallies) {
    if (t.passed === 0) out.push(`${t.file}: no passing test (${t.skipped.length} skipped of ${t.total}). A menu cannot be INTEGRATION_VERIFIED from skips.`);
    for (const s of t.skipped) if (!s.reason.trim()) out.push(`${t.file}: "${s.title}" skipped without a stated precondition.`);
  }
  return out;
}

export default class LiveGuard implements Reporter {
  private tallies = new Map<string, LiveTally>();

  onTestEnd(test: TestCase, result: TestResult): void {
    if (test.parent.project()?.name !== "stack-auth") return;
    const file = test.location.file.split("/").pop() ?? test.location.file;
    const t = this.tallies.get(file) ?? { file, passed: 0, skipped: [], total: 0 };
    t.total += 1;
    if (result.status === "passed") t.passed += 1;
    if (result.status === "skipped") t.skipped.push({ title: test.title, reason: test.annotations.find((a) => a.type === "skip")?.description ?? "" });
    this.tallies.set(file, t);
  }

  async onEnd(): Promise<{ status: FullResult["status"] } | undefined> {
    const tallies = [...this.tallies.values()];
    if (tallies.length === 0) return undefined;
    for (const t of tallies) {
      for (const s of t.skipped) console.log(`[live-guard] SKIPPED ${t.file}: ${s.title}: ${s.reason || "(no reason)"}`);
      console.log(`[live-guard] ${t.file}: ${t.passed} passed, ${t.skipped.length} skipped of ${t.total}`);
    }
    const failures = liveGuardFailures(tallies);
    for (const f of failures) console.error(`[live-guard] FAIL: ${f}`);
    return failures.length ? { status: "failed" } : undefined;
  }
}
