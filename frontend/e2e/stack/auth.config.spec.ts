import { expect, test } from "@playwright/test";
import type { components } from "../../src/api/generated/schema";
import { get, OPS, requireItems, requireGet, send, signIn } from "./auth.support";

// Connector registration and validation, workflow revisions and publication, activation validity. Real stack.
// Mutating tests need E2E_ALLOW_MUTATION=1 and inputs from the environment, so a shared stack is never changed
// by accident and no payload is invented here.

const mutate = process.env.E2E_ALLOW_MUTATION === "1";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("connectors: Forge Registry lists exactly what api_010 returns, with validation evidence", async ({ page }) => {
  const items = await requireItems(page, "api_010", "seed at least one connector (api_011) in the demo workspace");
  await page.goto("/connectors");
  await expect(page.getByRole("heading", { level: 1, name: "Forge Registry" })).toBeVisible();
  await expect(page.getByTestId("not-connected")).toHaveCount(0);
  await expect(page.getByTestId("unavailable")).toHaveCount(0);
  const first = items[0]!;
  await expect(page.getByText(String(first.name ?? first.id)).first()).toBeVisible();
  // A connector that was never validated must not read as validated.
  const state = String(first.lifecycle_state ?? "");
  expect(state, "api_010 item must carry lifecycle_state").not.toBe("");
  if (state !== "VALIDATED" && state !== "SHADOW_READY") {
    await expect(page.getByText("NOT OBSERVED").or(page.getByText(state)).first()).toBeVisible();
  }
});

test("connectors: register through the API, then validate, and the registry shows the new record", async ({ page }) => {
  test.skip(!mutate, "mutating test: set E2E_ALLOW_MUTATION=1 and E2E_CONNECTOR_JSON (a valid api_011 request body for a disposable connector)");
  const raw = process.env.E2E_CONNECTOR_JSON;
  test.skip(!raw, "E2E_CONNECTOR_JSON is required: the request body of api_011 is not invented by the tests");
  const body = JSON.parse(raw!) as Record<string, unknown>;
  await requireGet(page, "api_010");
  const created = await send(page, "POST", OPS.api_011.path, body);
  test.skip([404, 405, 501].includes(created.status()), `api_011 (POST /v1/connectors) is not served (HTTP ${created.status()})`);
  expect(created.status(), "api_011 register").toBeLessThan(300);
  const rec = (await created.json()) as { id: string };
  expect(typeof rec.id).toBe("string");
  const validated = await send(page, "POST", `/v1/connectors/${encodeURIComponent(rec.id)}/validate`, {});
  test.skip([404, 405, 501].includes(validated.status()), `api_014 (POST /v1/connectors/{id}/validate) is not served (HTTP ${validated.status()})`);
  expect(validated.status(), "api_014 validate is accepted or refused with an envelope, never a 5xx").toBeLessThan(500);
  await page.goto("/connectors");
  await expect(page.getByText(String(body.name ?? rec.id)).first()).toBeVisible();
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
  if (list.length > 0) await expect(page.getByText(list[0]!.id).first()).toBeVisible();
});

test("workflows: publish a contract revision (api_026) only with a current draft", async ({ page }) => {
  test.skip(!mutate, "mutating test: set E2E_ALLOW_MUTATION=1 and E2E_PUBLISH_CONTRACT_ID (a contract with a valid draft)");
  const id = process.env.E2E_PUBLISH_CONTRACT_ID;
  test.skip(!id, "E2E_PUBLISH_CONTRACT_ID is required");
  const before = await get(page, `/v1/contracts/${encodeURIComponent(id!)}/revisions`);
  test.skip([404, 405, 501].includes(before.status()), `api_023 is not served (HTTP ${before.status()})`);
  const n = ((await before.json()) as { items: unknown[] }).items.length;
  const res = await send(page, "POST", `/v1/contracts/${encodeURIComponent(id!)}/publish`, {});
  test.skip([404, 405, 501].includes(res.status()), `api_026 (POST /v1/contracts/{id}/publish) is not served (HTTP ${res.status()})`);
  expect(res.status(), "api_026 publish").toBeLessThan(300);
  const after = await get(page, `/v1/contracts/${encodeURIComponent(id!)}/revisions`);
  expect(((await after.json()) as { items: unknown[] }).items.length, "publish must add a revision").toBeGreaterThan(n);
});

test("activations: Governance shows api_070 records and never invents a validity", async ({ page }) => {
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
