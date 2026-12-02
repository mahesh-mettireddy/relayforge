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

/** Menus bound to implemented endpoints and what the shell (no backend) must show for them. */
const LIVE: Record<string, "session" | "no-run" | undefined> = { Overview: "session", "Run Explorer": "session", "Mission Control": "no-run" };

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test.use({ colorScheme: theme });

    for (const [label, path] of MENUS) {
      test(`${label} renders, is navigable and has no axe violations`, async ({ page }) => {
        await page.goto("/");
        if (path !== "/") await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: label, exact: true }).click();
        await expect(page).toHaveURL(new RegExp(`${path === "/" ? "/$" : path}$`));
        await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
        // Shell mode has no backend. Menus with a real page say so explicitly instead of showing data.
        const live = LIVE[label];
        if (live === "session") await expect(page.getByTestId("session-error")).toBeVisible();
        else if (live === "no-run") await expect(page.getByText("No run selected")).toBeVisible();
        else await expect(page.getByTestId("not-connected")).toBeVisible();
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

const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme overlays`, () => {
    test.use({ colorScheme: theme });

    test("command palette: Ctrl+K opens, filters, navigates, has no axe violations", async ({ page }) => {
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
      await page.keyboard.press("Control+k");
      const dialog = page.getByRole("dialog", { name: "Command palette" });
      await expect(dialog).toBeVisible();
      await expect(page.getByRole("combobox", { name: "Go to" })).toBeFocused();
      const results = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
      expect(results.violations).toEqual([]);
      await page.keyboard.type("run");
      await expect(dialog.getByRole("option")).toHaveCount(1);
      await page.keyboard.press("Enter");
      await expect(page).toHaveURL(/\/runs$/);
      await expect(dialog).toBeHidden();
      await expect(page.getByRole("heading", { level: 1, name: "Run Explorer" })).toBeVisible();
    });

    test("help dialog: ? opens, lists shortcuts, Escape closes, has no axe violations", async ({ page }) => {
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
      await page.keyboard.press("Shift+?");
      const dialog = page.getByRole("dialog", { name: "Keyboard shortcuts" });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText("g then a")).toBeVisible();
      const results = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
      expect(results.violations).toEqual([]);
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
    });
  });
}

test("g then a/r/o navigates and keeps Tab inside an open dialog", async ({ page }) => {
  await page.goto("/");
      await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.keyboard.press("g");
  await page.keyboard.press("a");
  await expect(page).toHaveURL(/\/approvals$/);
  await page.keyboard.press("g");
  await page.keyboard.press("r");
  await expect(page).toHaveURL(/\/runs$/);
  await page.keyboard.press("g");
  await page.keyboard.press("o");
  await expect(page).toHaveURL(/\/$/);
  await page.keyboard.press("Shift+?");
  const dialog = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press("Tab");
    expect(await dialog.evaluate((d) => d.contains(document.activeElement))).toBe(true);
  }
});

test("single-character shortcuts can be turned off", async ({ page }) => {
  await page.goto("/");
      await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.keyboard.press("Shift+?");
  await page.getByRole("checkbox", { name: "Enable single-character shortcuts" }).uncheck();
  await page.keyboard.press("Escape");
  await page.keyboard.press("g");
  await page.keyboard.press("a");
  await expect(page).toHaveURL(/\/$/);
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
});
