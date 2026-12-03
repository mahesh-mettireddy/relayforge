import { expect, test } from "@playwright/test";
import { signIn } from "./auth.support";

test("sign in, read runs from the API, sign out", async ({ page }) => {
  await signIn(page);
  await expect(page.getByText("Signed in")).toBeVisible();

  await page.goto("/runs");
  await expect(page.getByRole("heading", { level: 1, name: "Run Explorer" })).toBeVisible();
  // Real data or a real empty list. Never the not-connected placeholder.
  await expect(page.getByRole("table").or(page.getByRole("heading", { name: "No runs match" }))).toBeVisible();
  await expect(page.getByTestId("not-connected")).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("sign-in-required")).toBeVisible();
});
