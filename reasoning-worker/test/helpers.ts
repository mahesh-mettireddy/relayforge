// Test-only helpers. Token signing lives here and never in src/ (RF-A02). Production exclusion is tested in image.test.ts.
import { createHmac } from "node:crypto";
import type { AuthPolicy } from "../src/auth.js";
import type { Settings } from "../src/config.js";

export const SECRET = Buffer.from("test-secret-not-a-real-credential-0123456789");
export const NOW_S = 1_800_000_000;
export const NOW_MS = NOW_S * 1000;

export const policy = (overrides: Partial<AuthPolicy> = {}): AuthPolicy => ({
  keys: new Map([["current", SECRET]]),
  defaultKid: "current",
  issuer: "relayforge-worker",
  allowedSubjects: new Set(["worker-1"]),
  ...overrides,
});

export const goodClaims = (over: Record<string, unknown> = {}) => ({
  aud: "pi-gateway", iss: "relayforge-worker", sub: "worker-1", jti: `jti-${Math.random().toString(36).slice(2)}-x`,
  iat: NOW_S, exp: NOW_S + 60, op: "proposals:generate", ...over,
});

export function sign(
  claims: Record<string, unknown>,
  opts: { secret?: Buffer; header?: Record<string, unknown>; rawHeader?: string; rawPayload?: string } = {},
): string {
  const h = opts.rawHeader ?? Buffer.from(JSON.stringify(opts.header ?? { alg: "HS256", typ: "JWT" })).toString("base64url");
  const p = opts.rawPayload ?? Buffer.from(JSON.stringify(claims)).toString("base64url");
  const s = createHmac("sha256", opts.secret ?? SECRET).update(`${h}.${p}`).digest("base64url");
  return `${h}.${p}.${s}`;
}

export const settings = (over: Partial<Settings> = {}): Settings => ({
  port: 0,
  auth: policy(),
  providerKeyConfigured: false,
  maxBodyBytes: 4096,
  maxAggregateChars: 3000,
  limits: { maxCapabilities: 8, maxSections: 8, maxSectionChars: 1000, maxAggregateChars: 3000 },
  maxConcurrent: 4,
  replayCacheCapacity: 100,
  requestTimeoutMs: 5000,
  headersTimeoutMs: 2000,
  socketTimeoutMs: 6000,
  ...over,
});

const hex = (c: string) => c.repeat(64);
export function requestBody(extra: Record<string, unknown> = {}) {
  return {
    request_id: "req-1",
    correlation: { run_id: "11111111-1111-4111-8111-111111111111", step_id: "22222222-2222-4222-8222-222222222222", plan_revision: 1, trace_id: null },
    schema_id: "relayforge.proposal",
    schema_version: 1,
    model_profile: { profile_id: "prof-1", fingerprint: hex("a") },
    context: {
      envelope_id: "env-1", envelope_hash: hex("b"), dependency_vector_hash: hex("c"), destination_class: "INTERNAL",
      allowed_capabilities: [], sections: [{ kind: "TASK_STATE", untrusted: false, text: "synthetic" }],
    },
    budget: { max_input_tokens: 1000, max_output_tokens: 200, deadline_ms: 5000 },
    ...extra,
  };
}
