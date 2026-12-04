import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { FullResult, Reporter, TestCase, TestResult } from "@playwright/test/reporter";
import { readWriteGate, type WriteGateState } from "./writeGate";

export type Tier = "L1" | "L2";

export interface LiveTally {
  file: string;
  passed: number;
  /** Skips that no GATED annotation explains. */
  skipped: { title: string; reason: string; tier?: Tier }[];
  /** L2 specs that stopped at the closed write gate (see gateL2 in auth.support.ts). They are not passes. */
  gated?: { title: string; reason: string }[];
  /** L1 or L2 tests that failed and then passed on a retry. A flaky test is not a pass. */
  flaky?: { title: string; tier: Tier }[];
  /** Tests that failed or timed out, with their tier. */
  failed?: { title: string; tier: Tier }[];
  total: number;
}

/** Declared floor of passing tests for journey specs. Counts only L1 specs, every one of which must run. */
export const MIN_PASSES: Record<string, number> = {
  "auth.session.spec.ts": 1,
  "auth.session-lifecycle.spec.ts": 2,
  "auth.config.spec.ts": 5,
  "auth.runs.spec.ts": 9,
};

/**
 * L1 specs that cannot run yet, named by `file::title`. Each entry is printed in the job summary on every run and
 * must name what is missing. An unlisted L1 skip fails the run. Remove an entry when its precondition is seeded.
 */
export const KNOWN_L1_GAPS: Record<string, string> = {};

/**
 * The one registry of specs that may be GATED L2 (e2e/support/tiers.json), as `file::title`. A test body cannot make
 * itself L2: a GATED mark on a test outside this registry fails the run, whatever the gate state.
 */
export function loadGatedRegistry(): Set<string> {
  const file = path.join(path.dirname(fileURLToPath(import.meta.url)), "tiers.json");
  const doc = JSON.parse(readFileSync(file, "utf8")) as { gated: { file: string; title: string }[] };
  return new Set(doc.gated.map((g) => `${g.file}::${g.title}`));
}
export const GATED_REGISTRY: Set<string> = loadGatedRegistry();

// Only emit checked-in step names. Assertion errors can contain authenticated page data.
const SAFE_FAILURE_STEPS = new Set([
  "Read completed shadow run", "Download stored comparison", "Validate stored comparison",
  "Render shadow comparison", "Render deterministic provenance", "Render Mission Control for axe",
  "Render Context Inspector for axe", "Scan Mission Control with axe", "Scan Context Inspector with axe",
]);

// Pure verdict so the rules are unit tested (src/e2e-support/liveGuard.test.ts). Returns the failure messages.
//  - every spec file (one per menu area) needs at least one passing test, so one pass elsewhere cannot cover it
//  - a journey spec in MIN_PASSES needs at least its declared number of passes
//  - an L1 spec may not skip. Its preconditions are seeded through the real API (provision_ci_identity.py). The only
//    exception is a named entry of KNOWN_L1_GAPS, which is reported on every run
//  - an L2 spec (docs/TASKS.md tiers, ADR-22) is GATED, not passed, only while the write gate is CLOSED. When the gate
//    is OPEN or its state is unknown, an L2 skip, a GATED mark or an L2 failure fails the run
export function liveGuardFailures(
  tallies: LiveTally[],
  minPasses: Record<string, number> = MIN_PASSES,
  gate: WriteGateState = { open: false, reasons: [] },
  gaps: Record<string, string> = KNOWN_L1_GAPS,
  registry: Set<string> = GATED_REGISTRY,
): string[] {
  const out: string[] = [];
  if (tallies.reduce((n, t) => n + t.passed, 0) === 0) out.push("zero stack-auth tests passed. Skips are not acceptance evidence.");
  for (const t of tallies) {
    if (t.passed === 0) out.push(`${t.file}: no passing test (${t.skipped.length} skipped, ${(t.gated ?? []).length} gated of ${t.total}). A menu cannot be INTEGRATION_VERIFIED from skips or gates.`);
    const floor = minPasses[t.file];
    if (floor !== undefined && t.passed > 0 && t.passed < floor) out.push(`${t.file}: ${t.passed} passed, declared minimum is ${floor}.`);
    for (const s of t.skipped) {
      if (!s.reason.trim()) out.push(`${t.file}: "${s.title}" skipped without a stated precondition.`);
      else if ((s.tier ?? "L1") === "L2") {
        out.push(`${t.file}: L2 spec "${s.title}" skipped without a GATED mark${gate.open === false ? "" : " while the write gate is not confirmed closed"}.`);
      } else if (!(`${t.file}::${s.title}` in gaps)) {
        out.push(`${t.file}: L1 spec "${s.title}" skipped (${s.reason}). L1 preconditions are seeded, so this is a failure.`);
      }
    }
    for (const g of t.gated ?? []) {
      if (!registry.has(`${t.file}::${g.title}`)) out.push(`${t.file}: "${g.title}" is marked GATED but is not in e2e/support/tiers.json. Only registered L2 specs may be gated. An L1 test cannot be skipped this way.`);
      if (gate.open !== false) out.push(`${t.file}: "${g.title}" is GATED but the write gate is ${gate.open === true ? "OPEN" : "unreadable"}. An open gate means L2 specs must run and pass.`);
    }
    for (const f of t.flaky ?? []) {
      out.push(`${t.file}: ${f.tier} spec "${f.title}" failed and then passed on retry (FLAKY). A retried failure is not a pass.`);
    }
    for (const f of t.failed ?? []) {
      if (f.tier === "L2" && gate.open === true) out.push(`${t.file}: L2 spec "${f.title}" failed with the write gate OPEN.`);
    }
  }
  return out;
}

const tierOf = (test: TestCase): Tier =>
  test.annotations.some((a) => a.type === "tier" && a.description?.startsWith("L2")) ? "L2" : "L1";

export default class LiveGuard implements Reporter {
  private tallies = new Map<string, LiveTally>();

  onTestEnd(test: TestCase, result: TestResult): void {
    if (test.parent.project()?.name !== "stack-auth") return;
    if (process.env.GITHUB_ACTIONS === "true" && ["failed", "timedOut"].includes(result.status)) {
      const step = result.steps.find((item) => item.error && item.category === "test.step" && SAFE_FAILURE_STEPS.has(item.title));
      if (step) console.log(`::warning::Browser check failed during ${step.title}`);
    }
    const file = test.location.file.split("/").pop() ?? test.location.file;
    const t = this.tallies.get(file) ?? { file, passed: 0, skipped: [], gated: [], failed: [], flaky: [], total: 0 };
    t.total += 1;
    if (result.status === "passed") t.passed += 1;
    if (["failed", "timedOut"].includes(result.status) && result.retry === test.retries) t.failed?.push({ title: test.title, tier: tierOf(test) });
    if (result.status === "passed" && result.retry > 0 && test.outcome() === "flaky") t.flaky?.push({ title: test.title, tier: tierOf(test) });
    if (result.status === "skipped") {
      const gated = test.annotations.find((a) => a.type === "gated");
      if (gated) t.gated?.push({ title: test.title, reason: gated.description ?? "" });
      else t.skipped.push({ title: test.title, reason: test.annotations.find((a) => a.type === "skip")?.description ?? "", tier: tierOf(test) });
    }
    this.tallies.set(file, t);
  }

  async onEnd(): Promise<{ status: FullResult["status"] } | undefined> {
    const tallies = [...this.tallies.values()];
    if (tallies.length === 0) return undefined;
    const gate = readWriteGate();
    for (const t of tallies) {
      for (const s of t.skipped) console.log(`[live-guard] SKIPPED ${s.tier ?? "L1"} ${t.file}: ${s.title}: ${s.reason || "(no reason)"}`);
      for (const f of t.flaky ?? []) console.log(`[live-guard] FLAKY ${f.tier} ${t.file}: ${f.title}`);
      for (const g of t.gated ?? []) console.log(`[live-guard] GATED ${t.file}: ${g.title}: ${g.reason}`);
      console.log(`[live-guard] ${t.file}: ${t.passed} passed, ${t.skipped.length} skipped, ${(t.gated ?? []).length} gated of ${t.total}`);
    }
    const failures = liveGuardFailures(tallies, MIN_PASSES, gate);
    for (const f of failures) console.error(`[live-guard] FAIL: ${f}`);
    this.writeEvidence(tallies, gate, failures);
    return failures.length ? { status: "failed" } : undefined;
  }

  // The manifest lets scripts/ci/check_playwright_junit.py accept exactly these skips, and only while its own read of
  // the write gate is CLOSED. The summary lists every GATED spec and every known L1 gap with its reason.
  private writeEvidence(tallies: LiveTally[], gate: WriteGateState, failures: string[]): void {
    const gated = tallies.flatMap((t) => (t.gated ?? []).map((g) => ({ file: t.file, ...g })));
    const flaky = tallies.flatMap((t) => (t.flaky ?? []).map((f) => ({ file: t.file, ...f })));
    const gaps = tallies.flatMap((t) => t.skipped
      .filter((s) => `${t.file}::${s.title}` in KNOWN_L1_GAPS)
      .map((s) => ({ file: t.file, title: s.title, reason: KNOWN_L1_GAPS[`${t.file}::${s.title}`] ?? "" })));
    const dir = process.env.E2E_GUARD_DIR ?? "test-results";
    try {
      mkdirSync(dir, { recursive: true });
      writeFileSync(`${dir}/live-guard.json`, JSON.stringify({ gate: gate.open === null ? "UNKNOWN" : gate.open ? "OPEN" : "CLOSED", gated, gaps, flaky, failures }, null, 2));
    } catch { /* evidence is best effort, the verdict above does not depend on it */ }
    const summary = process.env.GITHUB_STEP_SUMMARY;
    if (!summary) return;
    const rows = [
      "### Browser live guard",
      `Write gate: **${gate.open === null ? "UNKNOWN" : gate.open ? "OPEN" : "CLOSED"}**. ${gate.reasons.slice(0, 7).join("; ")}`,
      "", `GATED L2 specs (reported, not passed): ${gated.length}`,
      ...gated.map((g) => `- \`${g.file}\` ${g.title}: ${g.reason}`),
      "", `Known L1 gaps (not passed): ${gaps.length}`,
      ...gaps.map((g) => `- \`${g.file}\` ${g.title}: ${g.reason}`), "",
    ];
    try { appendFileSync(summary, rows.join("\n") + "\n"); } catch { /* summary is optional */ }
  }
}
