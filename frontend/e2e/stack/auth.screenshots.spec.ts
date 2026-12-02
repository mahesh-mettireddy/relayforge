import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { get, OPS, signIn } from "./auth.support";

// Populated screenshots of the 13 menus from a real stack, written to docs/evidence/product-experience/screenshots/live/.
// Each shot first checks that the page shows real data (not-connected and unavailable states are absent), because a
// screenshot of an empty or error state is not evidence of a populated view.
const OUT = join(process.cwd(), "..", "docs", "evidence", "product-experience", "screenshots", "live");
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

test.skip(process.env.LIVE_SCREENSHOTS !== "1", "set LIVE_SCREENSHOTS=1 (with E2E_BASE_URL, E2E_USER, E2E_PASSWORD) to capture populated screenshots");

for (const theme of ["light", "dark"] as const) {
  test.describe(theme, () => {
    test.use({ colorScheme: theme, viewport: { width: 1440, height: 900 } });
    for (const [id, label, path] of MENUS) {
      test(`${label}`, async ({ page }) => {
        mkdirSync(OUT, { recursive: true });
        await signIn(page);
        const me = await get(page, OPS.api_004.path);
        expect(me.status(), "api_004 must answer for the signed-in user").toBe(200);
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible();
        await page.waitForLoadState("networkidle");
        await expect(page.getByTestId("not-connected")).toHaveCount(0);
        await expect(page.getByTestId("unavailable"), `${label} shows an unavailable state, not populated data`).toHaveCount(0);
        await page.screenshot({ path: join(OUT, `${id}-${theme}.png`) });
      });
    }
  });
}
