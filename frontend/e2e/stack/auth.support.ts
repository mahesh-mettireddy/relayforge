import { expect, test, type APIResponse, type Page } from "@playwright/test";
import { GATED_REGISTRY } from "../support/liveGuard";
import { gateReason, readWriteGate } from "../support/writeGate";

// Shared helpers for the live stack-auth specs. Nothing here intercepts or fabricates a response: every call goes
// to the real backend behind E2E_BASE_URL. Credentials come from the environment only.
//
// Rules the specs follow:
//  - A test first calls requireOps/requireData. If the stack does not serve an operation (404, 405, 501) or the demo
//    data it needs is absent, the test is skipped with a reason that names the operation id or the missing seed.
//  - A skipped test is never evidence of acceptance. The reporter in e2e/support/liveGuard.ts fails the run if any spec file
//    (menu area) has no passing test or a skip has no stated reason.
//  - A test that does run asserts on what the backend returned. There is no try/catch around an assertion.

export const CSRF_COOKIE = "__Host-rf_csrf";

export async function signIn(page: Page, user = process.env.E2E_USER, password = process.env.E2E_PASSWORD): Promise<void> {
  await page.goto("/auth/login");
  await page.locator("input[name=login]").fill(user ?? "");
  await page.locator("input[name=password]").fill(password ?? "");
  await page.locator("button[type=submit]").click();
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
}

export interface Op {
  id: string;
  method: "GET" | "POST" | "PUT" | "PATCH";
  path: string;
}

/** Operation catalogue. Ids and paths are copied from contracts/openapi.json. Add nothing that is not in it. */
export const OPS = {
  api_004: { id: "api_004", method: "GET", path: "/v1/me" },
  api_005: { id: "api_005", method: "GET", path: "/v1/workspaces" },
  api_010: { id: "api_010", method: "GET", path: "/v1/connectors" },
  api_011: { id: "api_011", method: "POST", path: "/v1/connectors" },
  api_014: { id: "api_014", method: "POST", path: "/v1/connectors/{id}/validate" },
  api_015: { id: "api_015", method: "GET", path: "/v1/capabilities" },
  api_020: { id: "api_020", method: "GET", path: "/v1/contracts" },
  api_023: { id: "api_023", method: "GET", path: "/v1/contracts/{id}/revisions" },
  api_026: { id: "api_026", method: "POST", path: "/v1/contracts/{id}/publish" },
  api_040: { id: "api_040", method: "POST", path: "/v1/runs" },
  api_041: { id: "api_041", method: "GET", path: "/v1/runs" },
  api_042: { id: "api_042", method: "GET", path: "/v1/runs/{id}" },
  api_043: { id: "api_043", method: "POST", path: "/v1/runs/{id}/commands" },
  api_044: { id: "api_044", method: "POST", path: "/v1/runs/{id}/cancel" },
  api_045: { id: "api_045", method: "GET", path: "/v1/runs/{id}/events" },
  api_046: { id: "api_046", method: "GET", path: "/v1/runs/{id}/actions" },
  api_047: { id: "api_047", method: "GET", path: "/v1/runs/{id}/context" },
  api_049: { id: "api_049", method: "GET", path: "/v1/runs/{id}/commands" },
  api_050: { id: "api_050", method: "GET", path: "/v1/approvals" },
  api_051: { id: "api_051", method: "GET", path: "/v1/approvals/{id}" },
  api_055: { id: "api_055", method: "POST", path: "/v1/actions/{id}/reconcile" },
  api_063: { id: "api_063", method: "GET", path: "/v1/eval-runs" },
  api_070: { id: "api_070", method: "GET", path: "/v1/activations" },
  api_090: { id: "api_090", method: "GET", path: "/v1/audit" },
} as const satisfies Record<string, Op>;

export type OpId = keyof typeof OPS;

const NOT_SERVED = new Set([404, 405, 501]);

/** Reads the CSRF cookie for mutating calls. The value is never logged. */
async function csrf(page: Page): Promise<string | undefined> {
  const cookies = await page.context().cookies();
  return cookies.find((c) => c.name === CSRF_COOKIE)?.value;
}

export async function get(page: Page, path: string): Promise<APIResponse> {
  return page.request.get(path);
}

export async function send(page: Page, method: "POST" | "PUT" | "PATCH", path: string, body: unknown, extra: Record<string, string> = {}): Promise<APIResponse> {
  const token = await csrf(page);
  return page.request.fetch(path, {
    method,
    data: body,
    headers: { "Idempotency-Key": crypto.randomUUID(), ...(token ? { "X-CSRF-Token": token } : {}), ...extra },
  });
}

/**
 * Skips the test, naming the operation ids, when the stack does not serve a GET operation. Only GET operations
 * are probed, so a probe never changes state. Mutating operations are required through their GET sibling and are
 * exercised by the test itself, which fails on an unexpected 404, 405 or 501.
 */
export async function requireGet(page: Page, ...ids: OpId[]): Promise<void> {
  for (const id of ids) {
    const op = OPS[id];
    if (op.method !== "GET") throw new Error(`requireGet: ${id} is not a GET operation`);
    if (op.path.includes("{")) throw new Error(`requireGet: ${id} needs a path parameter, use requireRunOp`);
    const res = await get(page, op.path);
    test.skip(NOT_SERVED.has(res.status()), `${id} (${op.method} ${op.path}) is not served by this stack (HTTP ${res.status()})`);
    expect(res.status(), `${id} ${op.path} must answer 2xx for a signed-in user`).toBeLessThan(300);
  }
}

/** Requires a per-run GET operation for a concrete run. */
export async function requireRunOp(page: Page, id: OpId, runId: string): Promise<APIResponse> {
  const op = OPS[id];
  const path = op.path.replace("{id}", encodeURIComponent(runId));
  const res = await get(page, path);
  test.skip(NOT_SERVED.has(res.status()), `${id} (${op.method} ${op.path}) is not served by this stack (HTTP ${res.status()})`);
  expect(res.status(), `${id} ${path} must answer 2xx`).toBeLessThan(300);
  return res;
}

export interface ItemList {
  items: Array<Record<string, unknown> & { id: string }>;
}

/** Lists a collection and returns its items. Skips when the stack has no such data (seed missing). */
export async function requireItems(page: Page, id: OpId, seedHint: string): Promise<ItemList["items"]> {
  await requireGet(page, id);
  const body = (await (await get(page, OPS[id].path)).json()) as Partial<ItemList>;
  expect(Array.isArray(body.items), `${id} must return a list envelope with items`).toBe(true);
  test.skip(body.items!.length === 0, `no data for ${id}: ${seedHint}`);
  return body.items!;
}

/** Fails (does not skip) when the account the tests sign in with has no session. */
export async function requireIdentity(page: Page): Promise<Record<string, unknown>> {
  const res = await get(page, OPS.api_004.path);
  expect(res.status(), "E2E_USER must resolve to a session on api_004 after signIn").toBe(200);
  return (await res.json()) as Record<string, unknown>;
}

/** Finds a run to inspect. Prefers `status` when given. Skips with the seed requirement when none exists. */
export async function requireRun(page: Page, seedHint: string, status?: string): Promise<{ id: string; status?: unknown }> {
  const items = await requireItems(page, "api_041", seedHint);
  const run = status ? items.find((r) => String(r.status).toLowerCase() === status) : items[0];
  test.skip(!run, `no run with status ${status}: ${seedHint}`);
  return run as { id: string; status?: unknown };
}

/**
 * Marks the running test as an L2 spec (docs/TASKS.md tiers, ADR-22) and stops it as GATED while the write gate is
 * CLOSED per the committed evidence. Call it first in the test body. The gate is read from
 * scripts/ci/check_write_gate.py, never from an environment switch. When the gate is OPEN or cannot be read the
 * test runs in full, so an open gate can never hide behind a skip (e2e/support/liveGuard.ts fails the run on that).
 */
export function gateL2(task: string): void {
  const info = test.info();
  const key = `${info.file.split("/").pop()}::${info.title}`;
  if (!GATED_REGISTRY.has(key)) throw new Error(`${key} calls gateL2 but is not registered in e2e/support/tiers.json. Only registered L2 specs may be gated.`);
  info.annotations.push({ type: "tier", description: `L2 ${task}` });
  const gate = readWriteGate();
  if (gate.open !== false) return;
  const reason = gateReason(task, gate);
  info.annotations.push({ type: "gated", description: reason });
  test.skip(true, reason);
}
