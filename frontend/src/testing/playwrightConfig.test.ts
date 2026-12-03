import { afterEach, describe, expect, it, vi } from "vitest";

async function loadUse(baseUrl: string | undefined) {
  vi.resetModules();
  if (baseUrl === undefined) vi.stubEnv("E2E_BASE_URL", "");
  else vi.stubEnv("E2E_BASE_URL", baseUrl);
  const mod = await import("../../playwright.config");
  return mod.default.use ?? {};
}

describe("playwright.config capture settings", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("turns trace, screenshot and video off for real-stack runs", async () => {
    const use = await loadUse("https://localhost:8443");
    expect(use.trace).toBe("off");
    expect(use.screenshot).toBe("off");
    expect(use.video).toBe("off");
  });

  it("keeps failure-only capture for local shell runs", async () => {
    const use = await loadUse(undefined);
    expect(use.trace).toBe("retain-on-failure");
    expect(use.screenshot).toBe("only-on-failure");
    expect(use.video).toBe("off");
  });
});
