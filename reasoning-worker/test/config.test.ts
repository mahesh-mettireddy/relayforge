import { describe, expect, it } from "vitest";
import { ConfigError, loadProviderSettings, parseSettings, supportsEnvProxy, type Env } from "../src/config.js";

const STRONG = Buffer.from("abcdefghijklmnopqrstuvwxyz0123456789ABCD");
const files: Record<string, Buffer> = { "/s/current": STRONG, "/s/previous": Buffer.from("ZYXWVUTSRQPONMLKJIHGFEDCBA9876543210zyxw"), "/s/key": Buffer.from("provider-key-value") };
const PROVIDER: Env = {
  MODEL_PROVIDER_KEY_FILE: "/s/key", MODEL_PROVIDER: "anthropic", MODEL_ID: "m-1", MODEL_ALLOWED_HOST: "API.example.test",
  HTTPS_PROXY: "http://egress-proxy:3128", NODE_USE_ENV_PROXY: "1",
};
const read = (p: string) => files[p] ?? null;
// A runtime that honours NODE_USE_ENV_PROXY, given explicitly so the result does not depend on the Node.js that runs
// the tests (CI pins 22.19.0 in reasoning-worker/.nvmrc).
const NODE = "22.21.0";
const base: Env = { GATEWAY_TOKEN_SECRET_FILE: "/s/current", GATEWAY_ALLOWED_SUBJECTS: "worker-1" };

function problems(env: Env, r = read): string[] {
  try {
    parseSettings(env, r, NODE);
    return [];
  } catch (e) {
    if (e instanceof ConfigError) return e.problems;
    throw e;
  }
}

describe("gateway configuration is validated at startup (RF-A04)", () => {
  it("accepts a strong configuration and reports the credential only as present or absent", () => {
    const s = parseSettings({ ...base, ...PROVIDER }, read, NODE);
    expect(s.providerKeyConfigured).toBe(true);
    expect(JSON.stringify(s)).not.toContain("provider-key-value");
    expect(parseSettings(base, read, NODE).providerKeyConfigured).toBe(false);
  });

  it("with a provider credential requires one provider, model, host and the egress proxy (fail closed)", () => {
    expect(problems({ ...base, ...PROVIDER })).toEqual([]);
    expect(problems({ ...base, MODEL_PROVIDER_KEY_FILE: "/s/key" }).length).toBe(5);
    for (const k of ["MODEL_PROVIDER", "MODEL_ID", "MODEL_ALLOWED_HOST", "HTTPS_PROXY", "NODE_USE_ENV_PROXY"]) {
      expect(problems({ ...base, ...PROVIDER, [k]: undefined }).length, k).toBe(1);
    }
    expect(problems({ ...base, ...PROVIDER, MODEL_ALLOWED_HOST: "evil.example/path" }).length).toBe(1);
    expect(problems({ ...base, ...PROVIDER, NODE_USE_ENV_PROXY: "0" }).join(" ")).toContain("NODE_USE_ENV_PROXY");
  });

  it("refuses a provider configuration on a Node.js runtime that would silently ignore the egress proxy", () => {
    for (const v of ["22.19.0", "22.20.9", "24.4.1", "23.11.0", "20.18.0", "garbage"]) expect(supportsEnvProxy(v), v).toBe(false);
    for (const v of ["v22.21.0", "22.23.4", "24.5.0", "25.0.0"]) expect(supportsEnvProxy(v), v).toBe(true);
    let err: unknown;
    try {
      parseSettings({ ...base, ...PROVIDER }, read, "22.19.0");
    } catch (e) {
      err = e;
    }
    expect(err).toBeInstanceOf(ConfigError);
    expect((err as ConfigError).problems.join(" ")).toContain("ignores NODE_USE_ENV_PROXY");
    expect(loadProviderSettings({ ...base, ...PROVIDER }, read, "22.19.0")).toBeNull();
    expect(parseSettings(base, read, "22.19.0").providerKeyConfigured).toBe(false); // no key: nothing to proxy
  });

  it("loads the provider credential separately from Settings and trims it", () => {
    const r = (p: string) => (p === "/s/key" ? Buffer.from("  provider-key-value\n") : read(p));
    expect(loadProviderSettings({ ...base, ...PROVIDER }, r, NODE)).toEqual({ providerId: "anthropic", modelId: "m-1", allowedHost: "api.example.test", apiKey: "provider-key-value" });
    expect(loadProviderSettings(base, r, NODE)).toBeNull();
    expect(loadProviderSettings({ ...PROVIDER, NODE_USE_ENV_PROXY: undefined }, r, NODE)).toBeNull();
  });

  it("rejects missing, short, empty and low-entropy secrets without leaking them", () => {
    expect(problems({ ...base, GATEWAY_TOKEN_SECRET_FILE: undefined }, read)).toHaveLength(1);
    for (const secret of ["", "tiny-pw", "a".repeat(64), "ab".repeat(40)]) {
      const p = problems(base, () => Buffer.from(secret));
      expect(p.length).toBeGreaterThan(0);
      expect(p.join(" ")).not.toContain(secret || "\u0000");
    }
  });

  it.each([
    ["PORT", "0"], ["PORT", "70000"], ["PORT", "abc"], ["PORT", "NaN"], ["PORT", "-1"], ["PORT", "80.5"],
    ["GATEWAY_MAX_CONCURRENT", "0"], ["GATEWAY_MAX_CONCURRENT", "1000"], ["GATEWAY_MAX_CONCURRENT", "-2"],
    ["GATEWAY_MAX_BODY_BYTES", "10"], ["GATEWAY_MAX_BODY_BYTES", "999999999"],
    ["GATEWAY_REQUEST_TIMEOUT_MS", "0"], ["GATEWAY_REQUEST_TIMEOUT_MS", "9999999"],
    ["GATEWAY_MAX_AGGREGATE_CHARS", "5000000"], ["GATEWAY_REPLAY_CACHE_CAPACITY", "0"],
  ])("rejects %s=%s", (k, v) => {
    expect(problems({ ...base, [k]: v }).length).toBeGreaterThan(0);
  });

  it("requires explicit authorized worker subjects and a sane issuer", () => {
    expect(problems({ ...base, GATEWAY_ALLOWED_SUBJECTS: "" }).length).toBeGreaterThan(0);
    expect(problems({ ...base, GATEWAY_ALLOWED_SUBJECTS: "bad subject" }).length).toBeGreaterThan(0);
    expect(problems({ ...base, GATEWAY_TOKEN_ISSUER: "x y" }).length).toBeGreaterThan(0);
  });

  it("rejects a headers timeout above the request timeout", () => {
    expect(problems({ ...base, GATEWAY_HEADERS_TIMEOUT_MS: "20000", GATEWAY_REQUEST_TIMEOUT_MS: "10000" }).length).toBeGreaterThan(0);
  });
});
