import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

// Real stack, no session. Needs the app and the API behind one ingress origin (E2E_BASE_URL).

test("the API refuses an anonymous read with the contract's error envelope", async ({ request }) => {
  const res = await request.get("/v1/runs");
  expect(res.status()).toBe(401);
  const body = await res.json();
  expect(body).toMatchObject({ code: "AUTH_REQUIRED", retryable: false });
  expect(typeof body.request_id).toBe("string");
});

test("Run Explorer asks for sign-in and shows no run data", async ({ page }) => {
  await page.goto("/runs");
  await expect(page.getByRole("heading", { level: 1, name: "Run Explorer" })).toBeVisible();
  const prompt = page.getByTestId("sign-in-required");
  await expect(prompt).toBeVisible();
  await expect(prompt.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/auth/login");
  await expect(page.getByTestId("runs-table")).toHaveCount(0);
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  expect(results.violations).toEqual([]);
});

test("Sign in leaves the app for the identity provider", async ({ page }) => {
  await page.goto("/runs");
  await page.getByTestId("sign-in-required").getByRole("link", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/dex\//);
});

test("a menu without an implemented endpoint shows the backend's real answer", async ({ page }) => {
  await page.goto("/approvals");
  await expect(page.getByTestId("not-connected")).toBeVisible();
  await page.getByRole("button", { name: "Check endpoint" }).click();
  await expect(page.getByTestId("endpoint-result")).toHaveText(/The backend answered (401|404|501)\b/);
});

test("no session or CSRF value is readable from web storage", async ({ page }) => {
  await page.goto("/runs");
  const stored = await page.evaluate(() => JSON.stringify({ l: { ...localStorage }, s: { ...sessionStorage } }));
  expect(stored).not.toMatch(/csrf|session|token/i);
});
