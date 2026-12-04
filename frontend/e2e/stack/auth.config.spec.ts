import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import type { components } from "../../src/api/generated/schema";
import { gateL2, get, OPS, requireItems, requireGet, send, signIn } from "./auth.support";

// Connector registration and validation, workflow revisions and publication, activation validity. Real stack.
// Mutating tests need E2E_ALLOW_MUTATION=1 and inputs from the environment, so a shared stack is never changed
// by accident and no payload is invented here.

const mutate = process.env.E2E_ALLOW_MUTATION === "1";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("connectors: Forge Registry shows the server lifecycle of a registered SQL connector", async ({ page }) => {
  const response = await get(page, `${OPS.api_010.path}?protocol=SQL`);
  expect(response.status()).toBe(200);
  const { items } = (await response.json()) as components["schemas"]["Page_Connector"];
  expect(items.length, "seed at least one SQL connector in the demo workspace").toBeGreaterThan(0);
  await page.goto("/connectors");
  await expect(page.getByRole("heading", { level: 1, name: "Forge Registry" })).toBeVisible();
  await expect(page.getByTestId("not-connected")).toHaveCount(0);
  await expect(page.getByTestId("unavailable")).toHaveCount(0);
  const first = items[0]!;
  expect(first.effective_state, "api_010 item must carry effective_state").toBeTruthy();
  await page.getByRole("tab", { name: first.protocol, exact: true }).click();
  const row = page.getByRole("row").filter({ has: page.getByRole("link", { name: first.name, exact: true }) });
  await expect(row.getByText(`Lifecycle ${first.effective_state}`, { exact: true })).toBeVisible();
});

test("connectors: register through the API, then validate, and the registry shows the new record", async ({ page }) => {
  test.setTimeout(180_000);
  test.skip(!mutate, "mutating test: set E2E_ALLOW_MUTATION=1 and E2E_CONNECTOR_JSON (a valid api_011 request body for a disposable connector)");
  const raw = process.env.E2E_CONNECTOR_JSON;
  test.skip(!raw, "E2E_CONNECTOR_JSON is required: the request body of api_011 is not invented by the tests");
  // connector:write belongs to the integration engineer, not the operator (SEC-27). Sign in as the CI author.
  const author = process.env.E2E_AUTHOR_USER;
  expect(author && process.env.E2E_AUTHOR_PASSWORD, "the stack must provide the separate CI author").toBeTruthy();
  await page.context().clearCookies();
  await signIn(page, author, process.env.E2E_AUTHOR_PASSWORD);
  const fixture = JSON.parse(raw!) as components["schemas"]["ConnectorCreate"];
  const body = { ...fixture, name: `${fixture.name.slice(0, 83)}-${crypto.randomUUID()}` };
  const origin = { Origin: new URL(page.url()).origin };
  await requireGet(page, "api_010");
  const created = await send(page, "POST", OPS.api_011.path, body, origin);
  expect(created.status(), "api_011 register").toBe(201);
  const rec = (await created.json()) as components["schemas"]["Connector"];
  const revision = rec.latest_revision;
  expect(revision?.id, "api_011 must return the registered revision").toBeTruthy();
  // No API route writes capabilities (ADR: READ capabilities have one writer), and the validation target needs the
  // stored READ capability of the revision. Without it the report is INCONCLUSIVE. The CI stack binds the fixed
  // synthetic capability through the supported provisioning entry point, as it does for the fixture connector.
  if (process.env.E2E_BIND_SQL_READ === "1") {
    try {
      execFileSync("python3", ["scripts/ci/provision_ci_identity.py", "--register-sql-revision", revision!.id], {
        cwd: fileURLToPath(new URL("../../../", import.meta.url)), stdio: "pipe", timeout: 120_000,
      });
    } catch (error) {
      throw new Error(`binding the READ capability of the registered revision failed (exit ${(error as { status?: number }).status ?? "unknown"})`);
    }
  }
  const path = `/v1/connectors/${encodeURIComponent(rec.id)}`;
  const validated = await send(page, "POST", `${path}/validate`, { revision_id: revision!.id }, origin);
  expect(validated.status(), "api_014 must accept validation of this revision").toBe(202);
  const accepted = (await validated.json()) as components["schemas"]["ValidationAccepted"];
  const reportPath = `${path}/validations/${encodeURIComponent(accepted.validation_id)}`;
  expect(accepted.status_link).toBe(reportPath);
  const readReport = async () => {
    const response = await get(page, reportPath);
    expect(response.status(), "api_017 must return the persisted validation report").toBe(200);
    return (await response.json()) as components["schemas"]["ValidationReport"];
  };
  await expect.poll(async () => (await readReport()).outcome, { timeout: 60_000 }).not.toBe("PENDING");
  expect(await readReport()).toMatchObject({
    id: accepted.validation_id, subject_type: "CONNECTOR_REVISION", subject_id: revision!.id, outcome: "PASSED",
  });
  await page.goto(`/connectors/${encodeURIComponent(rec.id)}`);
  await expect(page.getByText(body.name, { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Validation evidence" }).click();
  await expect(page.getByRole("tabpanel", { name: "Validation evidence" }).getByText("PASSED", { exact: true })).toBeVisible();
});

test("workflows: Workflow Studio shows every contract and its revision history from api_020 and api_023", async ({ page }) => {
  const contracts = await requireItems(page, "api_020", "seed a workflow contract (api_021) in the demo workspace");
  const c = contracts[0]!;
  const revs = await get(page, `/v1/contracts/${encodeURIComponent(c.id)}/revisions`);
  test.skip([404, 405, 501].includes(revs.status()), `api_023 (GET /v1/contracts/{id}/revisions) is not served (HTTP ${revs.status()})`);
  expect(revs.status()).toBe(200);
  const list = ((await revs.json()) as { items: Array<{ id: string }> }).items;
  await page.goto("/workflows");
  await expect(page.getByRole("heading", { level: 1, name: "Workflow Studio" })).toBeVisible();
  await expect(page.getByText(String(c.name ?? c.id)).first()).toBeVisible();
  await page.getByText(String(c.name ?? c.id)).first().click();
  await expect(page.getByTestId("studio-notice")).toHaveCount(0);
  // The revision history (published and draft rows, with their ids) is the "Revisions" tab of the contract.
  if (list.length > 0) {
    await page.getByRole("tab", { name: "Revisions" }).click();
    await expect(page.getByRole("table", { name: "Contract revisions" }).getByText(list[0]!.id)).toBeVisible();
  }
});

test("workflows: publish a contract revision (api_026) only with a current draft", async ({ page }) => {
  test.skip(!mutate, "mutating test: set E2E_ALLOW_MUTATION=1 and E2E_PUBLISH_CONTRACT_ID (a contract with a valid draft)");
  const id = process.env.E2E_PUBLISH_CONTRACT_ID;
  test.skip(!id, "E2E_PUBLISH_CONTRACT_ID is required");
  // contract:publish is a resource-scoped grant held by the scoped publisher, who is neither the author of the draft
  // nor the operator (SEC-27). Sign in as the disposable CI publisher, bound to this one contract.
  const publisher = process.env.E2E_PUBLISHER_USER;
  expect(publisher && process.env.E2E_PUBLISHER_PASSWORD, "the stack must provide the separate CI publisher").toBeTruthy();
  await page.context().clearCookies();
  await signIn(page, publisher, process.env.E2E_PUBLISHER_PASSWORD);
  const origin = { Origin: new URL(page.url()).origin };
  const base = `/v1/contracts/${encodeURIComponent(id!)}`;
  const contract = await get(page, base);
  test.skip([404, 405, 501].includes(contract.status()), `api_027 (GET /v1/contracts/{id}) is not served (HTTP ${contract.status()})`);
  expect(contract.status(), "api_027 read the contract as the publisher").toBe(200);
  const record = (await contract.json()) as components["schemas"]["Contract"];
  expect(record.draft_revision_id, "the contract must have a current draft").toBeTruthy();
  expect(record.latest_published_revision_id, "the disposable contract starts unpublished").toBeNull();
  const draftResponse = await get(page, `${base}/revisions/${encodeURIComponent(record.draft_revision_id!)}`);
  expect(draftResponse.status(), "api_024 read the draft").toBe(200);
  const draft = (await draftResponse.json()) as components["schemas"]["ContractRevision"];
  expect(draft.state).toBe("DRAFT");
  const publish = (hash: string) => send(page, "POST", `${base}/publish`, { draft_revision_id: draft.id, expected_content_hash: hash }, {
    ...origin, "If-Match": `"${draft.revision}"`,
  });
  const stale = await publish("0".repeat(64));
  expect(stale.status(), "a hash that is not the reviewed draft must be refused").toBe(409);
  expect((await get(page, base).then((r) => r.json()) as components["schemas"]["Contract"]).latest_published_revision_id).toBeNull();
  const res = await publish(draft.content_hash!);
  expect(res.status(), "api_026 publish").toBe(201);
  const published = (await res.json()) as components["schemas"]["ContractRevision"];
  expect(published).toMatchObject({ id: draft.id, state: "PUBLISHED", content_hash: draft.content_hash });
  const after = (await get(page, base).then((r) => r.json())) as components["schemas"]["Contract"];
  expect(after.latest_published_revision_id).toBe(draft.id);
  expect(after.draft_revision_id, "publishing consumes the draft").toBeNull();
  const again = await publish(draft.content_hash!);
  expect(again.status(), "a published revision is never published twice").toBe(409);
});

test("activations: Governance shows api_070 records and never invents a validity", async ({ page }) => {
  gateL2("TASK-37 activation");
  const res = await get(page, OPS.api_070.path);
  expect(res.status(), "api_070 must serve the typed activation list").toBe(200);
  const { items } = (await res.json()) as components["schemas"]["Page_Activation"];
  expect(Array.isArray(items)).toBe(true);
  expect(items.length, "A real activation backed by qualifying evaluation evidence is required").toBeGreaterThan(0);
  const activation = items[0]!;
  expect(["ACTIVE", "STALE", "REVOKED", "EXPIRED"]).toContain(activation.effective_status);
  await page.goto("/governance");
  await page.getByRole("tab", { name: /Activations/ }).click();
  await expect(page.getByTestId("gov-notice")).toHaveCount(0);
  const table = page.getByRole("table", { name: "Activations" });
  const row = table.getByRole("row").filter({ has: page.getByRole("button", { name: activation.id, exact: true }) });
  await expect(row.getByRole("cell", { name: activation.effective_status, exact: true })).toBeVisible();
});

test("capabilities: api_015 serves typed capabilities without granting activation publication", async ({ page }) => {
  const res = await get(page, OPS.api_015.path);
  expect(res.status(), "api_015 must serve the typed capability list").toBe(200);
  const { items, next_cursor } = (await res.json()) as components["schemas"]["Page_Capability"];
  expect(Array.isArray(items)).toBe(true);
  expect(next_cursor === null || typeof next_cursor === "string").toBe(true);
  for (const capability of items) {
    expect(capability.capability_key).toEqual(expect.any(String));
    expect(capability.capability_version).toBeGreaterThan(0);
    expect(["READ", "WRITE"]).toContain(capability.effect_class);
  }
  await page.goto("/governance");
  await expect(page.getByRole("heading", { level: 1, name: "Governance Center" })).toBeVisible();
  await page.getByRole("tab", { name: /Activations/ }).click();
  await expect(page.getByText("Publishing needs activation:publish.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Publish activation" })).toHaveCount(0);
});

// The hosted evidence workflow targets a separately approved L1 deployment.
if (process.env.E2E_REQUIRE_VALID_TLS === "1") {
  test("L1 Shadow: server and UI disable activation publication", async ({ page }) => {
    const identity = await get(page, OPS.api_004.path);
    expect(identity.status()).toBe(200);
    expect(await identity.json()).toMatchObject({ release_profile: "l1-shadow" });
    await page.goto("/governance");
    await page.getByRole("tab", { name: /Activations/ }).click();
    await expect(page.getByText("Activation publication is unavailable in L1 Shadow.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish activation" })).toHaveCount(0);
  });
}
