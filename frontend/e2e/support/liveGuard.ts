import type { FullResult, Reporter, TestCase, TestResult } from "@playwright/test/reporter";

export interface LiveTally {
  file: string;
  passed: number;
  skipped: { title: string; reason: string }[];
  total: number;
}

/** Declared floor of passing tests for journey specs. Half of the file's tests, so the skip rule and this floor agree. */
export const MIN_PASSES: Record<string, number> = {
  "auth.session.spec.ts": 1,
  "auth.session-lifecycle.spec.ts": 2,
  "auth.config.spec.ts": 3,
  "auth.runs.spec.ts": 7,
};

// Only emit checked-in step names. Assertion errors can contain authenticated page data.
const SAFE_FAILURE_STEPS = new Set([
  "Read completed shadow run", "Download stored comparison", "Validate stored comparison",
  "Render shadow comparison", "Render deterministic provenance", "Render Mission Control for axe",
  "Render Context Inspector for axe", "Scan Mission Control with axe", "Scan Context Inspector with axe",
]);

// Pure verdict so the rules are unit tested (src/e2e-support/liveGuard.test.ts). Returns the failure messages.
//  - every spec file (one per menu area) needs at least one passing test, so one pass elsewhere cannot cover it
//  - a file may not skip more tests than it passes (1 pass with 13 skips is not a verified menu)
//  - a journey spec in MIN_PASSES needs at least its declared number of passes
//  - a skip with no stated reason is not an explicit precondition and fails the run
export function liveGuardFailures(tallies: LiveTally[], minPasses: Record<string, number> = MIN_PASSES): string[] {
  const out: string[] = [];
  if (tallies.reduce((n, t) => n + t.passed, 0) === 0) out.push("zero stack-auth tests passed. Skips are not acceptance evidence.");
  for (const t of tallies) {
    if (t.passed === 0) out.push(`${t.file}: no passing test (${t.skipped.length} skipped of ${t.total}). A menu cannot be INTEGRATION_VERIFIED from skips.`);
    else if (t.skipped.length > t.passed) out.push(`${t.file}: ${t.skipped.length} skipped exceeds ${t.passed} passed of ${t.total}. Seed the stack so the preconditions hold.`);
    const floor = minPasses[t.file];
    if (floor !== undefined && t.passed > 0 && t.passed < floor) out.push(`${t.file}: ${t.passed} passed, declared minimum is ${floor}.`);
    for (const s of t.skipped) if (!s.reason.trim()) out.push(`${t.file}: "${s.title}" skipped without a stated precondition.`);
  }
  return out;
}

export default class LiveGuard implements Reporter {
  private tallies = new Map<string, LiveTally>();

  onTestEnd(test: TestCase, result: TestResult): void {
    if (test.parent.project()?.name !== "stack-auth") return;
    if (process.env.GITHUB_ACTIONS === "true" && ["failed", "timedOut"].includes(result.status)) {
      const step = result.steps.find((item) => item.error && item.category === "test.step" && SAFE_FAILURE_STEPS.has(item.title));
      if (step) console.log(`::warning::Browser check failed during ${step.title}`);
    }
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
