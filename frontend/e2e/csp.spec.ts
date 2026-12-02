import { expect, test } from "@playwright/test";
import { installApiFixtures } from "./fixtures";

// The ingress (deploy/caddy/Caddyfile) sends this exact policy. vite.config.ts sends it from `vite preview`.
const INGRESS_CSP = "default-src 'self'; frame-ancestors 'none'";

const ROUTES = [
  "/", "/mission", "/workflows", "/connectors", "/agents", "/governance", "/approvals", "/runs", "/context",
  "/evaluations", "/operations", "/docs", "/settings", "/workflows/w1", "/runs/r1", "/runs/r1/mission", "/runs/r1/context",
  "/connectors/c1", "/approvals/a1", "/studio/anything",
];

// KNOWN, DOCUMENTED EXCEPTION (docs/evidence/product-experience/frontend-production-interface.md, section 10).
// Radix Dialog (Drawer, ConfirmDialog) uses react-remove-scroll, which injects an inline <style> to lock body scroll
// while a modal is open. `default-src 'self'` blocks it (directive style-src-elem). The modal still works. Only the
// body scroll lock is lost. Any other directive (script-src, script-src-elem, connect-src, img-src, font-src,
// frame-ancestors...) is a failure, so an inline script, eval or external origin still fails this test.
const KNOWN_STYLE_DIRECTIVE = "style-src-elem";
const unexpected = (v: string[]) => v.filter((x) => !x.startsWith(`${KNOWN_STYLE_DIRECTIVE} `));
const violations = (page: import("@playwright/test").Page) =>
  page.evaluate(() => (window as unknown as { __cspViolations: string[] }).__cspViolations);

test.beforeEach(async ({ page }) => {
  await installApiFixtures(page);
  await page.addInitScript(() => {
    const w = window as unknown as { __cspViolations: string[] };
    w.__cspViolations = [];
    document.addEventListener("securitypolicyviolation", (e) => {
      w.__cspViolations.push(`${e.violatedDirective} blocked ${e.blockedURI || "inline"} at ${e.sourceFile}:${e.lineNumber}`);
    });
  });
});

test("the document is served with the ingress CSP", async ({ page }) => {
  const res = await page.goto("/");
  expect(res?.headers()["content-security-policy"]).toBe(INGRESS_CSP);
});

test("every route runs under the ingress CSP with no violation and no CSP console error", async ({ page }) => {
  const consoleCsp: string[] = [];
  page.on("console", (m) => {
    const t = m.text();
    if (/applying inline style violates/i.test(t)) return; // the known exception above, same event as the style-src-elem violation
    if (/content security policy|refused to (execute|apply|load|connect)|violates the following/i.test(t)) consoleCsp.push(t);
  });
  for (const path of ROUTES) {
    await page.goto(path);
    // A detail route may open a modal that hides the page heading from the accessibility tree.
    await expect(page.getByRole("heading").first(), path).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(unexpected(await violations(page)), path).toEqual([]);
  }
  // Overlays inject portals and styles at runtime.
  await page.goto("/");
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Shift+?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  expect(unexpected(await violations(page))).toEqual([]);
  expect(consoleCsp).toEqual([]);
});
