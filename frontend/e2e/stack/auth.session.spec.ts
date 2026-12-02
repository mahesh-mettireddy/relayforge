import { expect, test, type Page } from "@playwright/test";

// Real stack with a seeded identity-provider user (E2E_USER, E2E_PASSWORD). The credentials come from the
// environment only.

async function signIn(page: Page) {
  await page.goto("/auth/login");
  await page.locator("input[name=login]").fill(process.env.E2E_USER ?? "");
  await page.locator("input[name=password]").fill(process.env.E2E_PASSWORD ?? "");
  await page.locator("button[type=submit]").click();
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
}

test("sign in, read runs from the API, sign out", async ({ page }) => {
  await signIn(page);
  await expect(page.getByText("Signed in")).toBeVisible();

  await page.goto("/runs");
  await expect(page.getByRole("heading", { level: 1, name: "Run Explorer" })).toBeVisible();
  // Real data or a real empty list. Never the not-connected placeholder.
  await expect(page.getByTestId("runs-table").or(page.getByText("This workspace has no runs yet."))).toBeVisible();
  await expect(page.getByTestId("not-connected")).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
});

test("an unknown run is not found, not an error page", async ({ page }) => {
  await signIn(page);
  await page.goto("/runs/99999999-9999-4999-8999-999999999999");
  await expect(page.getByText("Not found.")).toBeVisible();
});

test("a run opens in Mission Control with a connection state", async ({ page }) => {
  await signIn(page);
  await page.goto("/runs");
  const first = page.getByTestId("runs-table").getByRole("link").first();
  // This scenario needs a run in the seeded workspace. Without one it fails instead of passing vacuously.
  await expect(first).toBeVisible();
  await first.click();
  await page.getByRole("link", { name: "Open in Mission Control" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Mission Control" })).toBeVisible();
  await expect(page.locator("[data-connection]").last()).toHaveAttribute("data-connection", /connected|stale|reconnecting/);
});
