import { defineConfig, devices } from "@playwright/test";

// Two modes.
//  - Without E2E_BASE_URL: shell tests run against the production build served by the Vite preview server.
//    There is no backend, so pages with real endpoints show their explicit session state.
//  - With E2E_BASE_URL (the Compose stack, one ingress origin that serves the app and the API): the `stack`
//    project runs e2e/stack/*.spec.ts. `stack-auth` (e2e/stack/auth.*.spec.ts) also needs E2E_USER and
//    E2E_PASSWORD for a seeded identity-provider user. A project whose inputs are missing is not created, so
//    it never reports as passed or skipped. CI records that case as NOT_STARTED.
const baseURL = process.env.E2E_BASE_URL || undefined;
const hasLogin = Boolean(process.env.E2E_USER && process.env.E2E_PASSWORD);
const desktop = { ...devices["Desktop Chrome"] };
const authViewport = process.env.E2E_AUTH_VIEWPORT;
const authenticated = authViewport === "android" ? { ...devices["Pixel 7"], browserName: "chromium" as const }
  : authViewport === "iphone" ? { ...devices["iPhone 13"], browserName: "chromium" as const } : desktop;
const screenshots = process.env.LIVE_SCREENSHOTS === "1";
const performance = process.env.LIVE_PERF === "1";

if ((screenshots || performance) && !(baseURL && hasLogin)) {
  throw new Error("Live evidence needs E2E_BASE_URL, E2E_USER and E2E_PASSWORD for a synthetic stack");
}

export default defineConfig({
  testDir: "e2e",
  retries: process.env.CI ? 1 : 0,
  // The live guard fails a stack-auth run in which no test passed, so all-skipped is never green.
  reporter: [
    ...(process.env.CI ? ([["junit", { outputFile: "test-results/junit.xml" }], ["html"]] as const) : ([["list"]] as const)),
    ...(baseURL && hasLogin ? ([["./e2e/support/liveGuard.ts"]] as const) : []),
  ],
  use: {
    baseURL: baseURL ?? "http://127.0.0.1:4173",
    ignoreHTTPSErrors: Boolean(baseURL) && process.env.E2E_REQUIRE_VALID_TLS !== "1",
    // Against the real stack the run types a password, so traces, screenshots and video must never be kept.
    trace: baseURL ? "off" : "retain-on-failure",
    screenshot: baseURL ? "off" : "only-on-failure",
    video: "off",
  },
  projects: baseURL
    ? [
        { name: "stack", testMatch: /stack[\\/](?!auth\.).*\.spec\.ts$/, use: desktop },
        ...(hasLogin ? [{ name: "stack-auth", testMatch: /stack[\\/]auth\.(?!(?:screenshots|perf)\.spec\.ts$).*\.spec\.ts$/, use: authenticated }] : []),
        ...(screenshots ? [{ name: "stack-screenshots", testMatch: "**/stack/auth.screenshots.spec.ts", use: desktop }] : []),
        ...(performance ? [{ name: "stack-perf", testMatch: "**/stack/auth.perf.spec.ts", use: desktop }] : []),
      ]
    : [{ name: "chromium", testMatch: /[\\/]e2e[\\/](shell|csp|a11y)\.spec\.ts$/, use: desktop }],
  webServer: baseURL
    ? undefined
    : {
        command: "npm run build && npm run preview -- --host 127.0.0.1 --port 4173",
        url: "http://127.0.0.1:4173",
        timeout: 120_000,
      },
});
