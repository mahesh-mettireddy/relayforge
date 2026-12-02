import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createGateway } from "../src/server.js";
import { NOW_MS, goodClaims, requestBody, settings, sign } from "./helpers.js";

function start(over: Parameters<typeof settings>[0] = {}) {
  const server = createGateway({ settings: settings(over), now: () => NOW_MS });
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

describe("gateway without a provider credential", () => {
  let g: { url: string; close: () => void };
  beforeAll(async () => { g = await start(); });
  afterAll(() => g.close());

  it("is live, and readiness reports four separate facts (RF-A05)", async () => {
    expect((await fetch(`${g.url}/health/live`)).status).toBe(200);
    expect(await (await fetch(`${g.url}/health/ready`)).json()).toEqual({
      status: "ok", provider_credential: "absent", provider_integration: "not_implemented",
      provider_availability: "unknown", model_available: false,
    });
  });

  it("returns a typed non-retryable MODEL_UNAVAILABLE failure with unknown usage and no proposal", async () => {
    const r = await post(g.url, sign(goodClaims()), requestBody());
    expect(r.status).toBe(200);
    const j = await r.json();
    expect(j).toMatchObject({ request_id: "req-1", status: "FAILED", proposal: null, failure: { code: "MODEL_UNAVAILABLE", retryable: false } });
    expect(j.usage.input_tokens).toEqual({ state: "UNKNOWN", value: null });
    expect(j.provider.model_id_reported).toBeNull();
  });

  it("rejects bad credentials with 401 or 403 and no detail", async () => {
    expect((await post(g.url, null, requestBody())).status).toBe(401);
    const r = await post(g.url, sign(goodClaims({ sub: "intruder" })), requestBody());
    expect(r.status).toBe(403);
    expect(await r.json()).toEqual({ code: "FORBIDDEN" });
  });

  it("rejects a replayed token", async () => {
    const t = sign(goodClaims({ jti: "replay-me-once-1" }));
    expect((await post(g.url, t, requestBody())).status).toBe(200);
    expect((await post(g.url, t, requestBody())).status).toBe(401);
  });

  it("rejects unexpected fields, bad types, bad JSON and oversize input without echoing user fields", async () => {
    const t = () => sign(goodClaims());
    const bad = await post(g.url, t(), requestBody({ "attacker-controlled-key": "x" }));
    expect(bad.status).toBe(422);
    expect(JSON.stringify(await bad.json())).not.toContain("attacker-controlled-key");
    expect((await post(g.url, t(), requestBody({ budget: { max_input_tokens: "1000", max_output_tokens: 1, deadline_ms: 1 } }))).status).toBe(422);
    expect((await post(g.url, t(), "not json")).status).toBe(422);
    expect((await post(g.url, t(), JSON.stringify(requestBody({ pad: "x".repeat(5000) })))).status).toBe(413);
  });

  it("enforces the aggregate input limit", async () => {
    const g2 = await start({ maxBodyBytes: 16384 });
    const big = requestBody();
    big.context.sections = Array.from({ length: 4 }, () => ({ kind: "EVIDENCE", untrusted: true, text: "x".repeat(900) }));
    try {
      expect((await post(g2.url, sign(goodClaims()), big)).status).toBe(422);
    } finally {
      g2.close();
    }
  });

  it("accepts no model-supplied authority fields", async () => {
    for (const k of ["tenant_id", "actor", "risk", "budget_override", "tools"]) {
      expect((await post(g.url, sign(goodClaims()), requestBody({ [k]: "x" }))).status).toBe(422);
    }
  });

  it("bounds concurrency", async () => {
    const small = await start({ maxConcurrent: 1 });
    try {
      // A request that stalls its body keeps the single slot busy.
      const net = await import("node:net");
      const port = Number(new URL(small.url).port);
      const sock = net.connect(port, "127.0.0.1");
      await new Promise<void>((r) => sock.on("connect", () => r()));
      sock.write(`POST /internal/v1/proposals HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer ${sign(goodClaims())}\r\nContent-Length: 100\r\n\r\n{`);
      await new Promise((r) => setTimeout(r, 100));
      const r = await post(small.url, sign(goodClaims()), requestBody());
      expect(r.status).toBe(429);
      expect(r.headers.get("retry-after")).toBe("1");
      sock.destroy();
    } finally {
      small.close();
    }
  });
});

describe("gateway with a credential but no provider integration", () => {
  it("reports the credential as configured but the model as not available, and fabricates nothing", async () => {
    const g = await start({ providerKeyConfigured: true });
    try {
      const ready = await (await fetch(`${g.url}/health/ready`)).json();
      expect(ready).toMatchObject({ provider_credential: "configured", provider_integration: "not_implemented", model_available: false });
      const j = await (await post(g.url, sign(goodClaims()), requestBody())).json();
      expect(j.status).toBe("FAILED");
      expect(j.proposal).toBeNull();
      expect(j.failure.retryable).toBe(false);
    } finally {
      g.close();
    }
  });
});
