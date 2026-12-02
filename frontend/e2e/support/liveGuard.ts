import type { FullResult, Reporter, TestCase, TestResult } from "@playwright/test/reporter";

// Fails a run of the stack-auth project that executed zero passing tests, so a run where every precondition
// skipped can never read as a pass. Skipped tests are listed with their reasons.
export default class LiveGuard implements Reporter {
  private passed = 0;
  private skipped: string[] = [];
  private seen = 0;

  onTestEnd(test: TestCase, result: TestResult): void {
    if (test.parent.project()?.name !== "stack-auth") return;
    this.seen += 1;
    if (result.status === "passed") this.passed += 1;
    if (result.status === "skipped") this.skipped.push(`${test.title}: ${test.annotations.find((a) => a.type === "skip")?.description ?? "skipped"}`);
  }

  async onEnd(result: FullResult): Promise<{ status: FullResult["status"] } | undefined> {
    if (this.seen === 0) return undefined;
    for (const s of this.skipped) console.log(`[live-guard] SKIPPED ${s}`);
    console.log(`[live-guard] stack-auth: ${this.passed} passed, ${this.skipped.length} skipped of ${this.seen}`);
    if (this.passed === 0) {
      console.error("[live-guard] FAIL: zero stack-auth tests passed. Skips are not acceptance evidence.");
      return { status: "failed" };
    }
    void result;
    return undefined;
  }
}
