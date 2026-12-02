import { createHmac } from "node:crypto";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createGateway } from "../src/server.js";

const SECRET = Buffer.from("test-secret-not-a-real-credential-0123456789");
const NOW_MS = 1_800_000_000_000;
const NOW_S = NOW_MS / 1000;

function sign(claims: Record<string, unknown>, secret: Buffer = SECRET, alg = "HS256"): string {
  const h = Buffer.from(JSON.stringify({ alg, typ: "JWT" })).toString("base64url");
  const p = Buffer.from(JSON.stringify(claims)).toString("base64url");
  const s = createHmac("sha256", secret).update(`${h}.${p}`).digest("base64url");
  return `${h}.${p}.${s}`;
}
const goodClaims = { aud: "pi-gateway", sub: "worker", jti: "j1", iat: NOW_S, exp: NOW_S + 60, op: "proposals:generate" };
const hex = (c: string) => c.repeat(64);

function body(extra: Record<string, unknown> = {}) {
  return {
    request_id: "req-1",
    correlation: { run_id: "run-1", step_id: "step-1", plan_revision: 1, trace_id: null },
    schema_id: "relayforge.proposal",
    schema_version: 1,
    model_profile: { profile_id: "prof-1", fingerprint: hex("a") },
    context: {
      envelope_id: "env-1",
      envelope_hash: hex("b"),
      dependency_vector_hash: hex("c"),
      destination_class: "INTERNAL",
      allowed_capabilities: [],
      sections: [{ kind: "TASK_STATE", untrusted: false, text: "synthetic" }],
    },
    budget: { max_input_tokens: 1000, max_output_tokens: 200, deadline_ms: 5000 },
    ...extra,
  };
}

function start(providerConfigured: boolean) {
  const server = createGateway({
    tokenSecret: SECRET,
    providerConfigured,
    maxBodyBytes: 4096,
    limits: { maxCapabilities: 8, maxSections: 8, maxSectionChars: 1000 },
    maxConcurrent: 4,
    now: () => NOW_MS,
  });
  return new Promise<{ url: string; close: () => void }>((resolve) =>
    server.listen(0, "127.0.0.1", () =>
      resolve({ url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, close: () => server.close() }),
    ),
  );
}

async function post(url: string, token: string | null, payload: unknown) {
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (token) headers["authorization"] = `Bearer ${token}`;
  return fetch(`${url}/internal/v1/proposals`, { method: "POST", headers, body: typeof payload === "string" ? payload : JSON.stringify(payload) });
}

describe("gateway without a provider key", () => {
  let g: { url: string; close: () => void };
  beforeAll(async () => { g = await start(false); });
  afterAll(() => g.close());

  it("is live and reports model_available=false (D-A10)", async () => {
    expect((await fetch(`${g.url}/health/live`)).status).toBe(200);
    const ready = await (await fetch(`${g.url}/health/ready`)).json();
    expect(ready).toEqual({ status: "ok", model_available: false });
  });

  it("returns a typed MODEL_UNAVAILABLE failure with unknown usage and no proposal", async () => {
    const r = await post(g.url, sign(goodClaims), body());
    expect(r.status).toBe(200);
    const j = await r.json();
    expect(j.status).toBe("FAILED");
    expect(j.proposal).toBeNull();
    expect(j.failure.code).toBe("MODEL_UNAVAILABLE");
    expect(j.usage.input_tokens).toEqual({ state: "UNKNOWN", value: null });
  });

  it.each([
    ["missing token", null, 401],
    ["wrong secret", sign(goodClaims, Buffer.from("another-secret-another-secret-0000")), 401],
    ["wrong audience", sign({ ...goodClaims, aud: "other" }), 401],
    ["expired", sign({ ...goodClaims, iat: NOW_S - 120, exp: NOW_S - 60 }), 401],
    ["lifetime above 60 s", sign({ ...goodClaims, exp: NOW_S + 61 }), 401],
    ["alg none style header", sign(goodClaims, SECRET, "none"), 401],
    ["wrong operation", sign({ ...goodClaims, op: "admin:everything" }), 403],
    ["missing jti", sign({ ...goodClaims, jti: undefined }), 401],
  ])("rejects %s", async (_n, token, status) => {
    expect((await post(g.url, token, body())).status).toBe(status);
  });

  it("rejects unexpected fields, bad types and oversize input", async () => {
    const t = sign(goodClaims);
    expect((await post(g.url, t, body({ actor: "root" }))).status).toBe(422);
    expect((await post(g.url, t, body({ budget: { max_input_tokens: "1000", max_output_tokens: 1, deadline_ms: 1 } }))).status).toBe(422);
    expect((await post(g.url, t, "not json")).status).toBe(422);
    expect((await post(g.url, t, JSON.stringify(body({ pad: "x".repeat(5000) })))).status).toBe(413);
  });

  it("accepts no model-supplied authority fields in the request", async () => {
    const t = sign(goodClaims);
    for (const k of ["tenant_id", "actor", "risk", "budget_override", "tools"]) {
      expect((await post(g.url, t, body({ [k]: "x" }))).status).toBe(422);
    }
  });
});

describe("gateway with a provider key but no provider integration yet", () => {
  it("answers 501 and never fabricates a proposal", async () => {
    const g = await start(true);
    try {
      const r = await post(g.url, sign(goodClaims), body());
      expect(r.status).toBe(501);
    } finally {
      g.close();
    }
  });
});
