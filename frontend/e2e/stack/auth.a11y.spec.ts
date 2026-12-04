import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { requireRun, signIn } from "./auth.support";

// axe on real populated pages, an error state and an open dialog, in both themes. Zero violations required.
const TAGS = ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"];

for (const theme of ["light", "dark"] as const) {
  test.describe(theme, () => {
    test.use({ colorScheme: theme });

    for (const [name, path] of [["Run Explorer", "/runs"], ["Forge Registry", "/connectors"], ["Approval Inbox", "/approvals"], ["Governance Center", "/governance"], ["Evaluation Lab", "/evaluations"], ["Operations", "/operations"], ["Settings", "/settings"]] as const) {
      test(`populated ${name}`, async ({ page }) => {
        await signIn(page);
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
        await page.waitForLoadState("networkidle");
        await expect(page.getByTestId("not-connected")).toHaveCount(0);
        const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
        expect(r.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
      });
    }

    test("a real run: Mission Control and Context Inspector", async ({ page }) => {
      await signIn(page);
      const run = await requireRun(page, "seed a run");
      for (const sub of ["mission", "context"]) {
        await test.step(sub === "mission" ? "Render Mission Control for axe" : "Render Context Inspector for axe", async () => {
          await page.goto(`/runs/${encodeURIComponent(run.id)}/${sub}`);
          // Mission Control keeps an SSE connection open. Wait for the rendered view instead.
          if (sub === "mission") {
            await expect(page.getByTestId("mission-header")).toBeVisible();
          } else {
            await expect(page.getByRole("heading", { level: 1, name: "Context Inspector" })).toBeVisible();
            await expect(
              page.getByRole("region", { name: "Budget composition" })
                .or(page.getByText(/No context has been built/)),
            ).toBeVisible();
          }
        });
        await test.step(sub === "mission" ? "Scan Mission Control with axe" : "Scan Context Inspector with axe", async () => {
          const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
          expect(r.violations.map((v) => `${sub} ${v.id}: ${v.nodes.length}`)).toEqual([]);
        });
      }
    });

    test("error state: an unknown run id shows the server error", async ({ page }) => {
      await signIn(page);
      await page.goto("/runs/does-not-exist");
      await page.waitForLoadState("networkidle");
      await expect(page.getByRole("alert").or(page.getByTestId("unavailable")).first()).toBeVisible();
      const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
      expect(r.violations.map((v) => v.id)).toEqual([]);
    });

    test("dialog state: the help dialog", async ({ page }) => {
      await signIn(page);
      await page.keyboard.press("?");
      const dialog = page.getByRole("dialog");
      await expect(dialog).toBeVisible();
      const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
      expect(r.violations.map((v) => v.id)).toEqual([]);
    });
  });
}
