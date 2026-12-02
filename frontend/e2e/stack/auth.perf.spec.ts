import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { requireRun, signIn } from "./auth.support";

// Real navigation timing, LCP, interaction latency and time to the first SSE-driven state on a real stack. The
// numbers are written as measured to docs/evidence/product-experience/perf-live.json. No budget is invented here:
// the test fails only if a measurement is missing.
const OUT = join(process.cwd(), "..", "docs", "evidence", "product-experience", "perf-live.json");

test.skip(process.env.LIVE_PERF !== "1", "set LIVE_PERF=1 (with E2E_BASE_URL, E2E_USER, E2E_PASSWORD) to measure");

test("measure navigation, LCP, interaction latency and SSE first state", async ({ page }) => {
  await signIn(page);
  const run = await requireRun(page, "seed a run");
  const out: Record<string, unknown> = { measured_at: new Date().toISOString(), base_url_set: true };

  await page.goto("/runs");
  await page.waitForLoadState("networkidle");
  const nav = await page.evaluate(() => {
    const n = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming;
    return { dom_content_loaded_ms: n.domContentLoadedEventEnd, load_ms: n.loadEventEnd, response_end_ms: n.responseEnd };
  });
  const lcp = await page.evaluate(
    () =>
      new Promise<number | null>((resolve) => {
        const po = new PerformanceObserver((l) => {
          const e = l.getEntries();
          resolve(e.length ? e[e.length - 1]!.startTime : null);
        });
        po.observe({ type: "largest-contentful-paint", buffered: true });
        setTimeout(() => resolve(null), 3_000);
      }),
  );
  expect(nav.load_ms, "navigation timing missing").toBeGreaterThan(0);
  expect(lcp, "LCP was not reported by the browser").not.toBeNull();
  out.navigation = nav;
  out.lcp_ms = lcp;

  const t0 = Date.now();
  await page.getByRole("link", { name: "Mission Control" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Mission Control" })).toBeVisible();
  out.interaction_nav_click_to_heading_ms = Date.now() - t0;

  const t1 = Date.now();
  await page.goto(`/runs/${encodeURIComponent(run.id)}/mission`);
  await expect(page.getByTestId("stream-state")).toHaveText(/Connected|Closed|Stale/, { timeout: 60_000 });
  out.sse_first_state_ms = Date.now() - t1;
  out.sse_first_state = await page.getByTestId("stream-state").innerText();

  mkdirSync(join(OUT, ".."), { recursive: true });
  writeFileSync(OUT, `${JSON.stringify(out, null, 2)}\n`);
});
