import { expect, test } from "@playwright/test";
import { installApiFixtures } from "./fixtures";

// The ingress (deploy/caddy/Caddyfile) must send this exact policy. vite.config.ts sends it from `vite preview`.
// No 'unsafe-inline' and no exception: Radix modals lock scroll through a CSS class (src/components/useScrollLock.ts).
const INGRESS_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

const ROUTES = [
  "/", "/mission", "/workflows", "/connectors", "/agents", "/governance", "/approvals", "/runs", "/context",
  "/evaluations", "/operations", "/docs", "/settings", "/workflows/w1", "/runs/r1", "/runs/r1/mission", "/runs/r1/context",
  "/connectors/c1", "/approvals/a1", "/studio/anything",
];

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
    if (/content security policy|refused to (execute|apply|load|connect)|violates the following/i.test(t)) consoleCsp.push(t);
  });
  for (const path of ROUTES) {
    await page.goto(path);
    // A detail route may open a modal that hides the page heading from the accessibility tree.
    await expect(page.getByRole("heading").first(), path).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(await violations(page), path).toEqual([]);
  }
  // Overlays inject portals and styles at runtime.
  await page.goto("/");
  // The shortcut listener mounts with the app shell. Wait for the shell before pressing the key.
  await expect(page.getByRole("button", { name: /command palette/i })).toBeVisible();
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Shift+?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  expect(await violations(page)).toEqual([]);
  expect(consoleCsp).toEqual([]);
});

test("drawers and confirm dialogs open under the strict policy with zero violations and a scroll lock", async ({ page }) => {
  const consoleCsp: string[] = [];
  page.on("console", (m) => {
    if (/content security policy|refused to (execute|apply|load|connect)|violates the following/i.test(m.text())) consoleCsp.push(m.text());
  });
  const cases: [string, string, string][] = [
    ["/workflows", "New contract", "New contract"],
    ["/connectors", "Register connector", "Register connector"],
  ];
  for (const [path, button, title] of cases) {
    await page.goto(path);
    const opener = page.getByRole("button", { name: button, exact: true });
    await opener.click();
    const dialog = page.getByRole("dialog", { name: title });
    await expect(dialog).toBeVisible();
    await expect(page.locator("body")).toHaveClass(/rf-scroll-locked/);
    expect(await page.evaluate(() => getComputedStyle(document.body).overflow)).toBe("hidden");
    await page.keyboard.press("Tab");
    expect(await dialog.evaluate((d) => d.contains(document.activeElement))).toBe(true);
    expect(await violations(page), path).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(page.locator("body")).not.toHaveClass(/rf-scroll-locked/);
    await expect(opener).toBeFocused();
  }
  // A route that opens its drawer on load (approval review).
  await page.goto("/approvals/a1");
  await expect(page.getByRole("dialog", { name: "Approval review" })).toBeVisible();
  expect(await violations(page)).toEqual([]);
  expect(consoleCsp).toEqual([]);
});
