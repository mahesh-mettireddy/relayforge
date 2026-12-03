import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { installApiFixtures } from "./fixtures";

// Run with SCREENSHOTS=1. Screenshots show the real UI against Playwright route-interception fixtures (empty lists,
// 501 for singletons), so they evidence layout and theming, not backend behaviour.
const OUT = join(process.cwd(), "..", "docs", "evidence", "product-experience", "screenshots");
const MENUS: [string, string, string][] = [
  ["overview", "Overview", "/"],
  ["mission", "Mission Control", "/mission"],
  ["studio", "Workflow Studio", "/workflows"],
  ["registry", "Forge Registry", "/connectors"],
  ["agents", "Agent Profiles", "/agents"],
  ["governance", "Governance Center", "/governance"],
  ["approvals", "Approval Inbox", "/approvals"],
  ["runs", "Run Explorer", "/runs"],
  ["context", "Context Inspector", "/context"],
  ["evaluations", "Evaluation Lab", "/evaluations"],
  ["operations", "Operations", "/operations"],
  ["docs", "Documentation", "/docs"],
  ["settings", "Settings", "/settings"],
];
const SIZES = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } } as const;

test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to capture");

for (const [sizeName, viewport] of Object.entries(SIZES)) {
  for (const theme of ["light", "dark"] as const) {
    test.describe(`${sizeName} ${theme}`, () => {
      test.use({ colorScheme: theme, viewport });
      for (const [id, label, path] of MENUS) {
        test(`${label}`, async ({ page }) => {
          mkdirSync(OUT, { recursive: true });
          await installApiFixtures(page);
          await page.goto(path);
          await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
          await page.waitForLoadState("networkidle");
          await page.screenshot({ path: join(OUT, `${id}-${sizeName}-${theme}.png`), fullPage: false });
        });
      }
    });
  }
}
