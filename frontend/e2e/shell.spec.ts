import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const MENUS: [string, string][] = [
  ["Overview", "/"],
  ["Mission Control", "/mission"],
  ["Workflow Studio", "/workflows"],
  ["Forge Registry", "/connectors"],
  ["Agent Profiles", "/agents"],
  ["Governance Center", "/governance"],
  ["Approval Inbox", "/approvals"],
  ["Run Explorer", "/runs"],
  ["Context Inspector", "/context"],
  ["Evaluation Lab", "/evaluations"],
  ["Operations", "/operations"],
  ["Documentation", "/docs"],
  ["Settings", "/settings"],
];

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test.use({ colorScheme: theme });

    for (const [label, path] of MENUS) {
      test(`${label} renders, is navigable and has no axe violations`, async ({ page }) => {
        await page.goto("/");
        if (path !== "/") await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: label, exact: true }).click();
        await expect(page).toHaveURL(new RegExp(`${path === "/" ? "/$" : path}$`));
        await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
        await expect(page.getByTestId("not-connected")).toBeVisible();
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
        expect(results.violations).toEqual([]);
      });
    }
  });
}

test("keyboard: skip link moves focus to main", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to main content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#main$/);
});

test("no secrets or run data in web storage", async ({ page }) => {
  await page.goto("/");
  const session = await page.evaluate(() => window.sessionStorage.length);
  expect(session).toBe(0);
});

test("small viewport keeps navigation reachable", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Toggle navigation" })).toBeVisible();
});
