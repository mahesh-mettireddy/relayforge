import { defineConfig, devices } from "@playwright/test";

// With E2E_BASE_URL set (full Compose stack) tests run against it. Without it, tests run
// against the production build served by the Vite preview server, which covers the shell only.
const baseURL = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: "e2e",
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["junit", { outputFile: "test-results/junit.xml" }], ["html"]] : "list",
  use: {
    baseURL: baseURL ?? "http://127.0.0.1:4173",
    ignoreHTTPSErrors: Boolean(baseURL),
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: baseURL
    ? undefined
    : {
        command: "npm run build && npm run preview -- --host 127.0.0.1 --port 4173",
        url: "http://127.0.0.1:4173",
        timeout: 120_000,
      },
});
