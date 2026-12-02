import { describe, expect, it } from "vitest";
import { ConfigError, parseSettings, type Env } from "../src/config.js";

const STRONG = Buffer.from("abcdefghijklmnopqrstuvwxyz0123456789ABCD");
const files: Record<string, Buffer> = { "/s/current": STRONG, "/s/previous": Buffer.from("ZYXWVUTSRQPONMLKJIHGFEDCBA9876543210zyxw"), "/s/key": Buffer.from("provider-key-value") };
const read = (p: string) => files[p] ?? null;
const base: Env = { GATEWAY_TOKEN_SECRET_FILE: "/s/current", GATEWAY_ALLOWED_SUBJECTS: "worker-1" };

function problems(env: Env, r = read): string[] {
  try {
    parseSettings(env, r);
    return [];
  } catch (e) {
    if (e instanceof ConfigError) return e.problems;
    throw e;
  }
}

describe("gateway configuration is validated at startup (RF-A04)", () => {
  it("accepts a strong configuration and reports the credential only as present or absent", () => {
    const s = parseSettings({ ...base, MODEL_PROVIDER_KEY_FILE: "/s/key" }, read);
    expect(s.providerKeyConfigured).toBe(true);
    expect(JSON.stringify(s)).not.toContain("provider-key-value");
    expect(parseSettings(base, read).providerKeyConfigured).toBe(false);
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
    ["GATEWAY_MAX_AGGREGATE_CHARS", "5000000"],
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
