import { expect, test } from "@playwright/test";
import { get, OPS, requireIdentity, requireGet, send, signIn } from "./auth.support";

// Authentication, logout, session expiry, workspace switching and isolation against the real stack.

test("api_004 identity is the signed-in user and logout ends the server session", async ({ page }) => {
  await signIn(page);
  const me = await requireIdentity(page);
  expect(Object.keys(me).length, "api_004 returned an empty identity").toBeGreaterThan(0);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
  // The server session must be gone, not only the client state.
  const after = await get(page, OPS.api_004.path);
  expect(after.status()).toBe(401);
  expect((await after.json()).code).toBe("AUTH_REQUIRED");
});

test("session expiry: dropping the cookies ends the session and clears cached data", async ({ page, context }) => {
  await signIn(page);
  await page.goto("/runs");
  await expect(page.getByRole("heading", { level: 1, name: "Run Explorer" })).toBeVisible();
  await context.clearCookies();
  await page.reload();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  const stored = await page.evaluate(() => JSON.stringify({ l: { ...localStorage }, s: { ...sessionStorage } }));
  expect(stored).not.toMatch(/csrf|session|token/i);
});

test("a mutation without the CSRF header is refused by the server", async ({ page }) => {
  await signIn(page);
  await requireGet(page, "api_010");
  // POST /v1/connectors (api_011) with no X-CSRF-Token. Must be refused before any validation of the body.
  const res = await page.request.post(OPS.api_011.path, { data: {}, headers: { "Idempotency-Key": crypto.randomUUID() } });
  test.skip([404, 405, 501].includes(res.status()), `api_011 (POST /v1/connectors) is not served (HTTP ${res.status()})`);
  expect([401, 403], `api_011 without CSRF returned ${res.status()}`).toContain(res.status());
});

test("switching to a workspace outside the session's memberships is refused", async ({ page }) => {
  await signIn(page);
  const before = await requireIdentity(page);
  const foreign = process.env.E2E_FOREIGN_WORKSPACE_ID;
  if (process.env.CI) expect(foreign, "CI must provision a separate workspace for a different principal").toBeTruthy();
  const denied = await send(page, "POST", "/v1/session/workspace", { workspace_id: foreign ?? crypto.randomUUID() }, {
    Origin: new URL(page.url()).origin,
  });
  expect(denied.status()).toBe(403);
  expect((await denied.json()).code).toBe("WORKSPACE_NOT_PERMITTED");
  expect((await requireIdentity(page)).workspace_id).toBe(before.workspace_id);
});

test("workspace switch changes data scope and a foreign run is refused", async ({ page }) => {
  await signIn(page);
  const current = await requireIdentity(page);
  await requireGet(page, "api_005");
  const body = (await (await get(page, OPS.api_005.path)).json()) as { items?: Array<{ id: string }> };
  expect(Array.isArray(body.items), "api_005 must return a list envelope with items").toBe(true);
  const spaces = body.items!;
  test.skip(spaces.length < 2, "workspace isolation needs two memberships for E2E_USER (api_005 returned fewer than 2). Seed a second workspace");
  await requireGet(page, "api_041");
  expect(spaces.some(({ id }) => id === current.workspace_id)).toBe(true);
  const other = spaces.find(({ id }) => id !== current.workspace_id)!;
  const runsA = (await (await get(page, OPS.api_041.path)).json()) as { items: Array<{ id: string }> };

  // Cookie-authenticated requests use the server session's workspace.
  await page.goto("/");
  const select = page.getByLabel("Workspace");
  await expect(select).toBeEnabled();
  await select.selectOption(other.id);
  await expect.poll(async () => (await requireIdentity(page)).workspace_id).toBe(other.id);
  await expect(select).toHaveValue(other.id);
  await requireGet(page, "api_041");
  const runsB = (await (await get(page, OPS.api_041.path)).json()) as { items: Array<{ id: string }> };
  const idsA = new Set(runsA.items.map((r) => r.id));
  for (const r of runsB.items) expect(idsA.has(r.id), `run ${r.id} appears in both workspaces`).toBe(false);
  expect(runsA.items.length, "CI must seed a run to verify cross-workspace read isolation").toBeGreaterThan(0);
  const cross = await get(page, `/v1/runs/${encodeURIComponent(runsA.items[0]!.id)}`);
  expect([403, 404], `cross-workspace read returned ${cross.status()}`).toContain(cross.status());
  await page.goto("/runs");
  await expect(page.getByTestId("not-connected")).toHaveCount(0);
  // The empty state renders a heading and a paragraph that both match, so strict mode needs one element.
  await expect(page.getByRole("table").or(page.getByRole("heading", { name: "No runs match" }))).toBeVisible();
});
