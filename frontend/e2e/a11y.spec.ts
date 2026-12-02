import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { installApiFixtures } from "./fixtures";

// Accessibility and responsive sweep: every menu, light and dark, 1280 / 768 / 375 wide, in the empty state (the
// fixtures serve identity and empty lists only, no invented data), the error state (every data endpoint answers 500)
// and with a drawer, the command palette or the help dialog open. Zero axe violations of any impact and no
// horizontal overflow of the page.
const MENUS: [string, string][] = [
  ["Overview", "/"], ["Mission Control", "/mission"], ["Workflow Studio", "/workflows"], ["Forge Registry", "/connectors"],
  ["Agent Profiles", "/agents"], ["Governance Center", "/governance"], ["Approval Inbox", "/approvals"], ["Run Explorer", "/runs"],
  ["Context Inspector", "/context"], ["Evaluation Lab", "/evaluations"], ["Operations", "/operations"], ["Documentation", "/docs"],
  ["Settings", "/settings"],
];
const WIDTHS = [1280, 768, 375];
const TAGS = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

async function failDataEndpoints(page: Page) {
  await page.route("**/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/v1/me" || p === "/v1/workspaces") return route.fallback();
    return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ code: "INTERNAL", message: "fixture failure", request_id: "e2e-req", retryable: false }) });
  });
}

async function audit(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  expect(results.violations.map((v) => `${v.impact} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`)).toEqual([]);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, "horizontal page overflow in px").toBeLessThanOrEqual(0);
}

for (const theme of ["light", "dark"] as const) {
  for (const width of WIDTHS) {
    test.describe(`${theme} ${width}px`, () => {
      test.use({ colorScheme: theme, viewport: { width, height: 800 } });

      for (const [label, path] of MENUS) {
        test(`${label}: empty state`, async ({ page }) => {
          await installApiFixtures(page);
          await page.goto(path);
          await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
          await page.waitForLoadState("networkidle");
          await audit(page);
        });
        test(`${label}: error state`, async ({ page }) => {
          await installApiFixtures(page);
          await failDataEndpoints(page);
          await page.goto(path);
          await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
          await page.waitForLoadState("networkidle");
          await audit(page);
        });
      }

      for (const [path, button, name] of [["/workflows", "New contract", "New contract"], ["/connectors", "Register connector", "Register connector"]] as const) {
        test(`${path}: ${name} drawer open`, async ({ page }) => {
          await installApiFixtures(page);
          await page.goto(path);
          await page.getByRole("button", { name: button, exact: true }).click();
          await expect(page.getByRole("dialog", { name })).toBeVisible();
          await audit(page);
        });
      }

      test("approval review drawer open", async ({ page }) => {
        await installApiFixtures(page);
        await page.goto("/approvals/a1");
        await expect(page.getByRole("dialog", { name: "Approval review" })).toBeVisible();
        await audit(page);
      });

      test("command palette and help dialog open", async ({ page }) => {
        await installApiFixtures(page);
        await page.goto("/");
        await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
        await page.keyboard.press("Control+k");
        await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
        await audit(page);
        await page.keyboard.press("Escape");
        await page.keyboard.press("Shift+?");
        await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
        await audit(page);
      });
    });
  }
}
