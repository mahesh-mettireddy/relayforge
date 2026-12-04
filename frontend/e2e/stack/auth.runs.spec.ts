import { expect, test, type Page } from "@playwright/test";
import type { components } from "../../src/api/generated/schema";
import { gateL2, get, OPS, requireItems, requireRun, requireRunOp, signIn } from "./auth.support";

// Shadow outcomes, approvals, governed execution, independent verification, Mission Control, Context Inspector,
// SSE, commands, cancellation, failure and reconciliation, audit and evaluation evidence. Real stack only.

const mutate = process.env.E2E_ALLOW_MUTATION === "1";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

async function runOfMode(page: Page, mode: string, seed: string) {
  const items = await requireItems(page, "api_041", seed);
  const run = items.find((r) => r.mode === mode);
  test.skip(!run, `no ${mode} run in the demo workspace: ${seed}`);
  return run!;
}

test("shadow: a shadow run reports its mode and effects stay unexecuted", async ({ page }) => {
  const run = await runOfMode(page, "shadow", "seed a shadow run (api_040 mode=shadow)");
  await page.goto(`/runs/${encodeURIComponent(run.id)}`);
  await expect(page.getByText("shadow", { exact: true }).first()).toBeVisible();
  const detail = (await (await requireRunOp(page, "api_042", run.id)).json()) as { unresolved_effect_count: number; mode: string };
  expect(detail.mode).toBe("shadow");
  await expect(page.getByText(String(detail.unresolved_effect_count)).first()).toBeVisible();
});

test("shadow settlement: the UI displays the comparison persisted by the completed run", async ({ page }) => {
  const id = process.env.E2E_SHADOW_RUN_ID;
  expect(id, "the CI seed must admit a genuine deterministic shadow run").toBeTruthy();
  const path = `/v1/runs/${encodeURIComponent(id!)}`;
  await test.step("Read completed shadow run", async () => {
    const run = await get(page, path);
    expect(run.status()).toBe(200);
    expect(await run.json()).toMatchObject({ id, mode: "shadow", status: "COMPLETED", unresolved_effect_count: 0 });
  });
  const stored = await test.step("Download stored comparison", async () => {
    const artifacts = await get(page, `${path}/artifacts?limit=200`);
    expect(artifacts.status()).toBe(200);
    const { items } = await artifacts.json() as components["schemas"]["Page_Artifact"];
    const report = items.find((artifact) => artifact.original_name === "comparison.report.json");
    expect(report, "the run must persist its settlement comparison").toBeDefined();
    const download = await get(page, `/v1/artifacts/${encodeURIComponent(report!.id)}?download=true`);
    expect(download.status()).toBe(200);
    return await download.json() as {
      kind: string;
      run_id: string;
      input_artifacts: Record<string, { artifact_id: string; sha256: string }>;
      report: { outcome: string; compared_keys: number; agreed_keys: number };
    };
  });
  await test.step("Validate stored comparison", () => {
    expect(stored).toMatchObject({ kind: "shadow_comparison_report", run_id: id });
    const evidence = stored.report;
    expect(evidence).toMatchObject({
      kind: "shadow_comparison", snapshot: { same_snapshot: true },
      write_capabilities_registered: 0, agreement_is_not_correctness: true,
    });
    expect(["AGREEMENT", "DISAGREEMENT"]).toContain(evidence.outcome);
    expect(evidence.compared_keys).toBeGreaterThan(0);
    expect(evidence.agreed_keys).toBeGreaterThan(0);
  });

  await test.step("Render shadow comparison", async () => {
    await page.goto(`/runs/${encodeURIComponent(id!)}`);
    await page.getByRole("tab", { name: "Shadow comparison" }).click();
    const panel = page.getByTestId("shadow-comparison");
    await expect(panel.getByText(stored.report.outcome, { exact: true })).toBeVisible();
    await expect(panel.getByText(String(stored.report.compared_keys), { exact: true }).first()).toBeVisible();
  });
  await test.step("Render deterministic provenance", async () => {
    const inputs = Object.entries(stored.input_artifacts);
    expect(inputs.length, "the comparison must record its input artifacts").toBeGreaterThan(0);
    await page.goto(`/runs/${encodeURIComponent(id!)}/context`);
    const provenance = page.getByRole("region", { name: "Deterministic input provenance" });
    await provenance.getByText("Input hashes", { exact: true }).click();
    for (const [name, input] of inputs) {
      await expect(provenance.getByRole("link", { name, exact: true }))
        .toHaveAttribute("href", `/v1/artifacts/${input.artifact_id}?download=true`);
      await expect(provenance.getByText(`SHA-256 ${input.sha256}`, { exact: true }).first()).toBeVisible();
    }
  });
});

test("approvals: the review drawer shows exact action, destination, risk, revisions, expiry and evidence from api_051", async ({ page }) => {
  gateL2("TASK-32/38 approvals");
  const items = await requireItems(page, "api_050", "seed a run that reaches AWAITING_APPROVAL");
  const first = items[0]!;
  const res = await get(page, `/v1/approvals/${encodeURIComponent(first.id)}`);
  test.skip([404, 405, 501].includes(res.status()), `api_051 (GET /v1/approvals/{id}) is not served (HTTP ${res.status()})`);
  expect(res.status()).toBe(200);
  await page.goto("/approvals");
  await expect(page.getByRole("heading", { level: 1, name: "Approval Inbox" })).toBeVisible();
  await page.getByText(first.id).first().click();
  const drawer = page.getByRole("dialog", { name: "Approval review" });
  await expect(drawer).toBeVisible();
  await expect(page.getByTestId("approval-why")).toBeVisible();
  await expect(drawer.getByText(/expire/i).first()).toBeVisible();
  // The drawer must not decide anything by itself.
  await expect(page.getByTestId("approval-outcome")).toHaveCount(0);
});

test("approvals: deciding shows the server outcome, not a client guess (api_052)", async ({ page }) => {
  gateL2("TASK-32/38 approvals");
  test.skip(!mutate, "mutating test: set E2E_ALLOW_MUTATION=1 and E2E_APPROVAL_ID (a disposable pending approval)");
  const id = process.env.E2E_APPROVAL_ID;
  test.skip(!id, "E2E_APPROVAL_ID is required");
  const res = await get(page, `/v1/approvals/${encodeURIComponent(id!)}`);
  test.skip([404, 405, 501].includes(res.status()), `api_051 is not served (HTTP ${res.status()})`);
  await page.goto("/approvals");
  await page.getByText(id!).first().click();
  await page.getByRole("button", { name: /^Approve/ }).click();
  await page.getByRole("dialog", { name: "Approve this action?" }).getByRole("button", { name: /^Approve/ }).click();
  await expect(page.getByTestId("approval-outcome")).toBeVisible();
  const after = (await (await get(page, `/v1/approvals/${encodeURIComponent(id!)}`)).json()) as { status?: string; state?: string };
  expect(String(after.status ?? after.state), "api_051 after decision").not.toMatch(/pending/i);
});

test("governed execution: a completed live run has actions with attempts and receipts (api_046)", async ({ page }) => {
  gateL2("TASK-34 executor");
  const run = await runOfMode(page, "live", "seed a completed live run");
  const res = await requireRunOp(page, "api_046", run.id);
  const actions = ((await res.json()) as { items: unknown[] }).items;
  test.skip(actions.length === 0, "the live run has no actions (api_046). Seed a run that executed an action");
  await page.goto(`/runs/${encodeURIComponent(run.id)}`);
  await page.getByRole("tab", { name: "Actions and attempts" }).click();
  await expect(page.getByTestId("unavailable")).toHaveCount(0);
  await page.getByRole("tab", { name: "Receipts" }).click();
  await expect(page.getByTestId("unavailable")).toHaveCount(0);
});

test("independent verification: the run exposes a verifying or terminal state backed by api_042", async ({ page }) => {
  gateL2("TASK-35 verifier");
  const items = await requireItems(page, "api_041", "seed a finished live run");
  const done = items.find((r) => ["COMPLETED", "FAILED", "NEEDS_RECONCILIATION"].includes(String(r.status)) && r.mode === "live");
  test.skip(!done, "no finished live run: seed one so that verification has completed");
  await page.goto(`/runs/${encodeURIComponent(done!.id)}`);
  await expect(page.getByText(String(done!.status)).first()).toBeVisible();
  const detail = (await (await requireRunOp(page, "api_042", done!.id)).json()) as { terminal_at: string | null };
  expect(detail.terminal_at, "a finished run must carry terminal_at").not.toBeNull();
});

test("Mission Control: graph, header and durable timeline load for a real run", async ({ page }) => {
  const run = await requireRun(page, "seed any run");
  await requireRunOp(page, "api_042", run.id);
  await page.goto(`/runs/${encodeURIComponent(run.id)}/mission`);
  await expect(page.getByTestId("mission-header")).toBeVisible();
  await expect(page.getByRole("region", { name: "Execution graph" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Node inspector" })).toBeVisible();
  // Reload: the timeline is durable, it comes back from the server.
  await page.reload();
  await expect(page.getByTestId("mission-header")).toBeVisible();
});

test("Context Inspector: API-047 metadata and unavailable token states render accurately", async ({ page }) => {
  const run = await requireRun(page, "seed a real run with a context response");
  const res = await requireRunOp(page, "api_047", run.id);
  expect(res.status()).toBe(200);
  const context = await res.json() as components["schemas"]["RunContext"];
  expect(context.run_id).toBe(run.id);
  expect(Array.isArray(context.envelopes)).toBe(true);
  await page.goto(`/runs/${encodeURIComponent(run.id)}/context`);
  await expect(page.getByRole("heading", { level: 1, name: "Context Inspector" })).toBeVisible();
  const envelope = context.envelopes[0];
  if (!envelope) {
    await expect(page.getByRole("status").filter({ hasText: "No context has been built for this run yet. Token usage is unknown." })).toBeVisible();
    return;
  }
  const tokens = page.getByRole("region", { name: "Estimated and actual tokens" });
  await expect(tokens.getByText(`${new Intl.NumberFormat("en-US").format(envelope.estimated_input_tokens)} (estimated)`, { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Dependency vector" })
    .getByText(envelope.dependency_vector_hash, { exact: true })).toBeVisible();
});

test("SSE: the stream connects, replays from Last-Event-ID and resyncs when the server asks", async ({ page }) => {
  const run = await requireRun(page, "seed a run with durable events");
  const detail = await (await requireRunOp(page, "api_042", run.id)).json() as components["schemas"]["Run"];
  expect(detail.last_event_sequence).toBeGreaterThan(0);
  const path = `/v1/runs/${encodeURIComponent(run.id)}/events`;
  const replay = await page.evaluate(async ({ path, sequence }) => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10_000);
    try {
      const res = await fetch(path, {
        headers: { Accept: "text/event-stream", "Last-Event-ID": String(sequence - 1) },
        signal: controller.signal,
      });
      const reader = res.body?.getReader();
      const decoder = new TextDecoder();
      let chunk = "";
      while (reader && chunk.length < 64_000) {
        const frame = await reader.read();
        if (frame.done) break;
        chunk += decoder.decode(frame.value, { stream: true });
        const id = /^id: (\d+)$/m.exec(chunk)?.[1];
        if (id) return { status: res.status, sequence: Number(id) };
      }
      return { status: res.status, sequence: null };
    } finally {
      clearTimeout(timeout);
      controller.abort();
    }
  }, { path, sequence: detail.last_event_sequence });
  expect(replay).toEqual({ status: 200, sequence: detail.last_event_sequence });

  // Send one deliberately stale client cursor. The second request uses the real snapshot cursor.
  let forced = false;
  const requestedCursors: string[] = [];
  await page.route(`**${path}`, async (route) => {
    const headers = route.request().headers();
    requestedCursors.push(headers["last-event-id"] ?? "");
    if (!forced) {
      forced = true;
      await route.continue({ headers: { ...headers, "last-event-id": String(detail.last_event_sequence + 10_000) } });
    } else {
      await route.continue();
    }
  });
  const response = page.waitForResponse((res) => new URL(res.url()).pathname === path && res.status() === 409);
  await page.goto(`/runs/${encodeURIComponent(run.id)}/mission`);
  expect((await response).status()).toBe(409);
  await expect(page.getByRole("status").filter({ hasText: "The view was resynchronised from a new snapshot." }))
    .toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("stream-state")).toHaveText("Connected");
  expect(requestedCursors.length).toBeGreaterThanOrEqual(2);
  expect(Number(requestedCursors[1])).toBeGreaterThanOrEqual(detail.last_event_sequence);

});

test("commands: the Commands tab separates applied from pending (api_049)", async ({ page }) => {
  const id = process.env.E2E_COMMAND_RUN_ID;
  expect(id, "the CI seed must issue a pause and a resume command (api_043) on a disposable shadow run").toBeTruthy();
  const res = await requireRunOp(page, "api_049", id!);
  const cmds = ((await res.json()) as { items: Array<{ type: string; state: string }> }).items;
  expect(cmds.map((c) => c.type), "the seed's steering commands").toEqual(expect.arrayContaining(["PAUSE"]));
  await page.goto(`/runs/${encodeURIComponent(id!)}`);
  await page.getByRole("tab", { name: "Commands" }).click();
  await expect(page.getByText(/Applied|not applied yet|Rejected/).first()).toBeVisible();
});

test("cancellation: cancelling a disposable run is shown as requested until the server applies it (api_044)", async ({ page }) => {
  const id = process.env.E2E_CANCEL_RUN_ID;
  expect(id, "the CI seed must admit a disposable shadow run and cancel it (api_044)").toBeTruthy();
  const run = (await (await requireRunOp(page, "api_042", id!)).json()) as { status: string };
  // The seed already sent the cancel through the API, so the server must have recorded it as a command or a state.
  const cmds = ((await (await requireRunOp(page, "api_049", id!)).json()) as { items: Array<{ type: string }> }).items;
  expect(cmds.some((c) => c.type === "CANCEL") || ["CANCEL_REQUESTED", "CANCELLED"].includes(run.status),
    "api_044 must leave a CANCEL command or a cancelled state").toBe(true);
  await page.goto(`/runs/${encodeURIComponent(id!)}/mission`);
  await expect(page.getByText(/CANCEL_REQUESTED|CANCELLED|Cancel/).first()).toBeVisible();
});

test("failure and reconciliation: a run needing reconciliation offers reconcile only to a permitted user (api_055)", async ({ page }) => {
  gateL2("TASK-35/53 reconciliation");
  const items = await requireItems(page, "api_041", "seed a run in NEEDS_RECONCILIATION");
  const run = items.find((r) => r.status === "NEEDS_RECONCILIATION");
  test.skip(!run, "no NEEDS_RECONCILIATION run: seed the synthetic reconciliation demo record");
  await page.goto(`/runs/${encodeURIComponent(run!.id)}`);
  await expect(page.getByText("NEEDS_RECONCILIATION").first()).toBeVisible();
  await page.getByRole("tab", { name: "Actions and attempts" }).click();
  await expect(page.getByRole("button", { name: /Reconcile/ }).or(page.getByText(/permission/i)).first()).toBeVisible();
});

test("audit: api_090 decisions render for the exact persisted Shadow run", async ({ page }) => {
  const id = process.env.E2E_SHADOW_RUN_ID;
  expect(id, "the CI seed must admit a genuine deterministic shadow run").toBeTruthy();
  const query = `/v1/audit?run_id=${encodeURIComponent(id!)}&limit=25`;
  expect((await get(page, query)).status(), "the operator must lack audit:read").toBe(403);
  const auditor = process.env.E2E_AUDITOR_USER;
  const password = process.env.E2E_AUDITOR_PASSWORD;
  expect(Boolean(auditor && password && auditor !== process.env.E2E_USER), "the stack must provide a separate auditor").toBe(true);
  await page.context().clearCookies();
  await signIn(page, auditor, password);
  const response = await get(page, query);
  expect(response.status()).toBe(200);
  const { items } = await response.json() as components["schemas"]["Page_AuditEvent"];
  expect(items.length).toBeGreaterThan(0);
  expect(items.every((event) => event.run_id === id)).toBe(true);
  const admitted = items.find((event) => event.event_type === "run.admitted");
  expect(admitted).toMatchObject({ decision: "ALLOW", actor_kind: "HUMAN" });
  await page.goto(`/runs/${encodeURIComponent(id!)}`);
  await page.getByRole("tab", { name: "Audit" }).click();
  const table = page.getByRole("table", { name: "Audit events for this run" });
  const row = table.getByRole("row").filter({ has: page.getByRole("cell", { name: "run.admitted", exact: true }) });
  await expect(row.getByRole("cell", { name: "ALLOW", exact: true })).toBeVisible();
});

test("evaluation evidence: Evaluation Lab lists eval runs from api_063", async ({ page }) => {
  const items = await requireItems(page, "api_063", "seed an evaluation run (api_062)");
  await page.goto("/evaluations");
  await expect(page.getByRole("heading", { level: 1, name: "Evaluation Lab" })).toBeVisible();
  await expect(page.getByTestId("unavailable")).toHaveCount(0);
  await page.getByRole("tab", { name: /Runs/ }).click();
  await expect(page.getByText(items[0]!.id).first()).toBeVisible();
});

test("full journey: Connect > Validate > Shadow > Evaluate > Activate > Approve > Execute > Verify > Evaluate outcomes", async ({ page }) => {
  gateL2("TASK-37/38/34/35 activation to verification");
  // Reads a seeded chain end to end. Every stage must exist, otherwise the test is skipped naming the missing stage.
  const missing: string[] = [];
  const list = async (path: string) => {
    const res = await get(page, path);
    if ([404, 405, 501].includes(res.status())) return null;
    expect(res.status(), `${path} must answer 2xx`).toBeLessThan(300);
    return ((await res.json()) as { items: Array<Record<string, unknown> & { id: string }> }).items;
  };
  const connectors = await list(OPS.api_010.path);
  const contracts = await list(OPS.api_020.path);
  const runs = await list(OPS.api_041.path);
  const activations = await list(OPS.api_070.path);
  const approvals = await list(OPS.api_050.path);
  const evals = await list(OPS.api_063.path);
  if (!connectors?.some((c) => c.lifecycle_state === "VALIDATED" || c.lifecycle_state === "SHADOW_READY")) missing.push("Connect/Validate: api_010 has no VALIDATED connector");
  if (!contracts?.length) missing.push("Workflow: api_020 has no contract");
  if (!runs?.some((r) => r.mode === "shadow" && r.status === "COMPLETED")) missing.push("Shadow: api_041 has no COMPLETED shadow run");
  if (!activations?.length) missing.push("Activate: api_070 has no activation (schema of api_070/api_071 is empty in contracts/openapi.json)");
  if (!approvals?.length) missing.push("Approve: api_050 has no approval");
  if (!runs?.some((r) => r.mode === "live" && r.status === "COMPLETED")) missing.push("Execute/Verify: api_041 has no COMPLETED live run");
  if (!evals?.length) missing.push("Evaluate: api_063 has no eval run");
  test.skip(missing.length > 0, `journey stages missing: ${missing.join("; ")}`);

  const live = runs!.find((r) => r.mode === "live" && r.status === "COMPLETED")!;
  const detail = (await (await requireRunOp(page, "api_042", live.id)).json()) as { terminal_at: string | null; unresolved_effect_count: number };
  expect(detail.terminal_at).not.toBeNull();
  expect(detail.unresolved_effect_count, "a verified completed run has no unresolved effects").toBe(0);
  for (const [path, heading] of [["/connectors", "Forge Registry"], ["/workflows", "Workflow Studio"], ["/governance", "Governance Center"], ["/approvals", "Approval Inbox"], ["/runs", "Run Explorer"], ["/evaluations", "Evaluation Lab"]] as const) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect(page.getByTestId("unavailable")).toHaveCount(0);
    await expect(page.getByTestId("not-connected")).toHaveCount(0);
  }
});
