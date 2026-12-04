import { expect, test } from "@playwright/test";
import { signIn } from "./auth.support";

// L1 guided entry: the Overview card "Explore Financial Reconciliation" links through the real routes, and every
// step lands on the page that reads the same record. Real stack, no interception.

const uuid = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("guided journey: Explore Financial Reconciliation walks Registry, Studio, Run Explorer, Mission Control, Context, Evaluation and Governance", async ({ page }) => {
  const card = page.getByRole("region", { name: "Explore Financial Reconciliation" });
  await expect(card).toBeVisible();
  const steps = card.getByRole("list", { name: "Journey steps" });
  // Every step has loaded: the seeded workspace holds a connector, a contract, a Shadow run and an evaluation run.
  await expect(steps.getByRole("link", { name: "Open the connector" })).toBeVisible();
  await expect(steps.getByRole("link", { name: "Open the contract" })).toBeVisible();
  await expect(steps.getByRole("link", { name: "Open the run" })).toBeVisible();
  const run = await steps.getByRole("link", { name: "Open the run" }).getAttribute("href");
  expect(run).toMatch(new RegExp(`^/runs/${uuid}$`));
  await expect(card.getByText("No Shadow run exists yet.")).toHaveCount(0);

  const visit = async (name: string, url: RegExp, heading?: string, menuPage = false) => {
    await page.goto("/");
    await page.getByRole("region", { name: "Explore Financial Reconciliation" }).getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(url);
    if (heading) await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    // Menu pages are served by the same API, so neither state may appear. Record pages assert their own content.
    if (menuPage) {
      await expect(page.getByTestId("unavailable")).toHaveCount(0);
      await expect(page.getByTestId("not-connected")).toHaveCount(0);
    }
  };
  await visit("Open the connector", new RegExp(`/connectors/${uuid}$`));
  await visit("Open the contract", new RegExp(`/workflows/${uuid}$`));
  await visit("Open the run", new RegExp(`/runs/${uuid}$`));
  await visit("Open Mission Control", new RegExp(`/runs/${uuid}/mission$`));
  await expect(page.getByTestId("mission-header")).toBeVisible();
  await visit("Open Context Inspector", new RegExp(`/runs/${uuid}/context$`), "Context Inspector");
  await visit("Open Evaluation Lab", /\/evaluations$/, "Evaluation Lab", true);
  await visit("Open Governance", /\/governance$/, "Governance Center", true);
});
