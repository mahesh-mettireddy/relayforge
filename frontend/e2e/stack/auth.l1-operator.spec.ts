import AxeBuilder from "@axe-core/playwright";
import { readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import type { components } from "../../src/api/generated/schema";
import { get, signIn } from "./auth.support";

const phase = process.env.E2E_L1_PHASE;
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

if (phase) {
  test("L1 operator: start Shadow and read persisted business evidence", async ({ page, baseURL }) => {
    test.setTimeout(150_000);
    expect(baseURL).toBe("http://localhost:8080");
    expect(["admit", "resume"]).toContain(phase);
    const contractId = process.env.E2E_DEMO_CONTRACT_ID ?? "";
    const record = process.env.E2E_L1_RUN_FILE ?? "";
    expect(contractId).toMatch(uuid);
    expect(record).toBeTruthy();
    await signIn(page);
    const identity = await get(page, "/v1/me");
    expect(identity.status()).toBe(200);
    expect(await identity.json()).toMatchObject({ roles: expect.arrayContaining(["operator"]), release_profile: "l1-shadow" });

    let runId: string;
    if (phase === "admit") {
      await page.goto(`/workflows/${contractId}`);
      await page.getByRole("tab", { name: "Run eligibility" }).click();
      await expect(page.getByRole("button", { name: "Start live run" })).toBeDisabled();
      await page.getByRole("button", { name: "Start shadow run" }).click();
      const dialog = page.getByRole("dialog", { name: "Start shadow run?" });
      await dialog.getByLabel("Goal").fill("Reconcile the settlement file against the legacy ledger");
      await dialog.getByLabel("Inputs (JSON)", { exact: true }).fill(JSON.stringify({
        baseline_file: "baseline_result.json",
        left_file: "settlement_2026-12-01.csv",
        right_snapshot_file: "ledger_2026-12-01.csv",
      }));
      const admission = page.waitForResponse((res) => new URL(res.url()).pathname === "/v1/runs" && res.request().method() === "POST");
      await dialog.getByRole("button", { name: "Start run", exact: true }).click();
      const response = await admission;
      expect(response.status()).toBe(202);
      const accepted = await response.json() as components["schemas"]["RunAccepted"];
      runId = accepted.run_id;
      expect(runId).toMatch(uuid);
      await expect(page).toHaveURL(new RegExp(`/runs/${runId}$`));
    } else {
      runId = readFileSync(record, "utf8").trim();
      expect(runId).toMatch(uuid);
    }
    await page.goto(`/runs/${runId}/mission`);
    await expect(page.getByTestId("mission-header")).toBeVisible();
    await expect(page.getByTestId("stream-state")).toHaveText("Connected");
    const path = `/v1/runs/${runId}`;
    await expect.poll(async () => {
      const response = await get(page, path);
      expect(response.status()).toBe(200);
      return (await response.json() as components["schemas"]["Run"]).status;
    }, { timeout: 100_000 }).toBe("COMPLETED");

    const response = await get(page, `${path}/artifacts`);
    expect(response.status()).toBe(200);
    const { items } = await response.json() as components["schemas"]["Page_Artifact"];
    const report = items.find((item) => item.original_name === "comparison.report.json");
    expect(report?.source_run_id).toBe(runId);
    const download = await get(page, `/v1/artifacts/${report!.id}?download=true`);
    expect(download.status()).toBe(200);
    const comparison = await download.json() as {
      run_id: string;
      input_artifacts: Record<string, { artifact_id: string; sha256: string }>;
      report: { outcome: string; candidate_counts: { matched: number }; compared_keys: number };
    };
    const { expected } = JSON.parse(readFileSync(new URL(
      "../../../evals/financial-reconciliation/dev/EVAL-C01-dev-full.json", import.meta.url,
    ), "utf8")) as { expected: { matched_count: number; unmatched_count: number; total_difference: string } };
    expect(comparison).toMatchObject({
      run_id: runId,
      report: { snapshot: { same_snapshot: true }, write_capabilities_registered: 0,
        candidate_counts: { matched: expected.matched_count }, compared_keys: expected.matched_count + expected.unmatched_count },
    });

    await page.goto(`/runs/${runId}`);
    await page.getByRole("tab", { name: "Shadow comparison" }).click();
    const result = page.getByTestId("shadow-comparison");
    await expect(result.getByText(comparison.report.outcome, { exact: true })).toBeVisible();
    await expect(result.getByText(expected.total_difference, { exact: true })).toBeVisible();

    expect((await get(page, `/v1/audit?run_id=${runId}`)).status()).toBe(403);

    await page.getByRole("link", { name: "Open Context Inspector" }).click();
    const provenance = page.getByRole("region", { name: "Deterministic input provenance" });
    await provenance.getByText("Input hashes", { exact: true }).click();
    expect(Object.keys(comparison.input_artifacts).sort()).toEqual(["baseline", "ledger", "left", "snapshot"]);
    for (const [name, source] of Object.entries(comparison.input_artifacts)) {
      await expect(provenance.getByRole("link", { name, exact: true }))
        .toHaveAttribute("href", `/v1/artifacts/${source.artifact_id}?download=true`);
      await expect(provenance.getByText(`SHA-256 ${source.sha256}`, { exact: true }).first()).toBeVisible();
    }
    const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    expect(scan.violations.map(({ id }) => id)).toEqual([]);

    const evalId = process.env.E2E_EVAL_RUN_ID ?? "";
    expect(evalId).toMatch(uuid);
    const evaluated = await get(page, `/v1/eval-runs/${evalId}`);
    expect(evaluated.status()).toBe(200);
    const evaluation = await evaluated.json() as components["schemas"]["EvalRun"];
    const persistedRun = await (await get(page, path)).json() as components["schemas"]["Run"];
    expect(evaluation.contract_revision_id).toBe(persistedRun.contract_revision_id);
    expect(["COMPLETED", "INCONCLUSIVE"]).toContain(evaluation.state);
    await page.goto(`/evaluations?tab=report&run=${evalId}`);
    const reportPanel = page.getByRole("tabpanel", { name: "Report" });
    await reportPanel.getByText("Evaluation ID and evidence hashes", { exact: true }).click();
    await expect(reportPanel.getByText(evaluation.dataset_hash, { exact: true })).toBeVisible();

    const auditor = process.env.E2E_AUDITOR_USER;
    const password = process.env.E2E_AUDITOR_PASSWORD;
    expect(Boolean(auditor && password && auditor !== process.env.E2E_USER)).toBe(true);
    await page.context().clearCookies();
    await signIn(page, auditor, password);
    const auditIdentity = await get(page, "/v1/me");
    expect(auditIdentity.status()).toBe(200);
    expect(await auditIdentity.json()).toMatchObject({ roles: expect.arrayContaining(["auditor"]) });
    await page.goto(`/runs/${runId}`);
    await page.getByRole("tab", { name: "Audit" }).click();
    const audit = page.getByRole("table", { name: "Audit events for this run" });
    const row = audit.getByRole("row").filter({ has: page.getByRole("cell", { name: "run.admitted", exact: true }) });
    await expect(row.getByRole("cell", { name: "ALLOW", exact: true })).toBeVisible();
    if (phase === "admit") writeFileSync(record, `${runId}\n`, { mode: 0o600 });
  });
}
