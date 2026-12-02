import { afterEach, describe, expect, it, vi } from "vitest";
import { createApiClient } from "./client";
import { toApiError } from "./errors";
import { createIntentKeys, fingerprintIntent, INTENT_MAX_ENTRIES, INTENT_TTL_MS, newIdempotencyKey, SecureContextRequiredError } from "./idempotency";
import { looksLikeSecretValue } from "./redaction";
import { redact } from "../pages/studio/kit";
import { toSafeArtifact } from "../pages/runs/runModel";

afterEach(() => vi.unstubAllGlobals());

function recorder(script: (Response | Error)[]) {
  const keys: (string | null)[] = [];
  const fetchImpl = ((req: Request) => {
    keys.push(req.headers.get("Idempotency-Key"));
    const r = script.shift()!;
    return r instanceof Error ? Promise.reject(r) : Promise.resolve(r);
  }) as unknown as typeof fetch;
  return { keys, client: createApiClient("http://localhost", fetchImpl) };
}
const post = (c: ReturnType<typeof createApiClient>, body: object = { a: 1 }) =>
  (c as unknown as { POST: (p: string, i: unknown) => Promise<unknown> }).POST("/v1/connectors/{id}/validate", {
    params: { path: { id: "c1" }, header: { "Idempotency-Key": newIdempotencyKey() } },
    body,
  }).catch(() => undefined);

describe("idempotency key reuse", () => {
  it("reuses the key when a retry follows a network error or 5xx", async () => {
    const { keys, client } = recorder([new TypeError("network"), new Response("{}", { status: 503 }), new Response("{}", { status: 200 })]);
    await post(client);
    await post(client);
    await post(client);
    expect(new Set(keys).size).toBe(1);
  });

  it("uses a new key after a definitive response and for a different body", async () => {
    const { keys, client } = recorder([new Response("{}", { status: 409 }), new Response("{}", { status: 200 }), new Response("{}", { status: 200 })]);
    await post(client);
    await post(client);
    await post(client, { a: 2 });
    expect(new Set(keys).size).toBe(3);
  });

  it("generates v4 ids with getRandomValues when randomUUID is missing, and fails closed without crypto", () => {
    vi.stubGlobal("crypto", { getRandomValues: (a: Uint8Array) => a.fill(7) });
    expect(newIdempotencyKey()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    vi.stubGlobal("crypto", {});
    expect(() => newIdempotencyKey()).toThrow();
  });
});

describe("value-shaped redaction", () => {
  it("redacts URLs with credentials, presigned URLs and token shapes under neutral keys", () => {
    const out = redact({
      note: "https://bucket.s3.amazonaws.com/o?X-Amz-Signature=abc",
      memo: "s3://bucket/key",
      remark: "see https://user:pw@host.example/x",
      other: "Authorization: Bearer abcdefgh12345678",
      fine: "https://api.example.com/v1",
    }) as Record<string, string>;
    expect(out.note).toBe("[redacted]");
    expect(out.memo).toBe("[redacted]");
    expect(out.remark).toBe("[redacted]");
    expect(out.other).toBe("[redacted]");
    expect(out.fine).toBe("https://api.example.com/v1");
    expect(looksLikeSecretValue("plain text")).toBe(false);
  });

  it("drops artifact fields whose value is a storage URL", () => {
    const a = toSafeArtifact({ id: "a1", name: "s3://bucket/report.pdf", checksum: "abc" });
    expect(a).toEqual({ id: "a1", checksum: "abc" });
  });
});

describe("intent key store bounds", () => {
  it("evicts the least recently used entry beyond the cap", () => {
    const k = createIntentKeys({ maxEntries: 2 });
    k.keyFor("a", "ka");
    k.keyFor("b", "kb");
    k.keyFor("a", "ignored"); // a is now most recent
    k.keyFor("c", "kc"); // evicts b
    expect(k.size).toBe(2);
    expect(k.keyFor("a", "new-a")).toBe("ka");
    expect(k.keyFor("b", "new-b")).toBe("new-b");
  });

  it("expires entries after the TTL so a late retry is a new intent", () => {
    let t = 0;
    const k = createIntentKeys({ ttlMs: 1000, now: () => t });
    expect(k.keyFor("a", "k1")).toBe("k1");
    t = 999;
    expect(k.keyFor("a", "k2")).toBe("k1");
    t = 1001;
    expect(k.keyFor("a", "k3")).toBe("k3");
  });

  it("clear drops every pending key", () => {
    const k = createIntentKeys();
    k.keyFor("a", "k1");
    k.clear();
    expect(k.size).toBe(0);
    expect(k.keyFor("a", "k2")).toBe("k2");
  });

  it("does not retain the request body, only a fingerprint", async () => {
    const intents = createIntentKeys();
    const seen: string[] = [];
    const spy = { ...intents, keyFor: (f: string, p: string) => (seen.push(f), intents.keyFor(f, p)) };
    const fetchImpl = (() => Promise.resolve(new Response("{}", { status: 503 }))) as unknown as typeof fetch;
    const client = createApiClient("http://localhost", fetchImpl, { intents: spy });
    await (client as unknown as { POST: (p: string, i: unknown) => Promise<unknown> })
      .POST("/v1/connectors/{id}/validate", { params: { path: { id: "c1" }, header: { "Idempotency-Key": newIdempotencyKey() } }, body: { password: "hunter2-secret" } })
      .catch(() => undefined);
    expect(seen).toHaveLength(1);
    expect(seen[0]).not.toContain("hunter2");
    expect(seen[0]).toMatch(/^[0-9a-f]{20,}$/);
    expect(intents.size).toBe(1);
  });

  it("the session clears pending intent keys on reset (logout, workspace change)", async () => {
    const { SessionScope } = await import("../session/sessionScope");
    const { QueryClient } = await import("@tanstack/react-query");
    const k = createIntentKeys();
    k.keyFor("a", "k1");
    const scope = new SessionScope(new QueryClient());
    scope.registerClear(() => k.clear());
    scope.reset();
    expect(k.size).toBe(0);
  });
});

describe("SHA-256 intent fingerprint without a fallback (C)", () => {
  it("matches the SHA-256 test vector for a single part", async () => {
    expect(await fingerprintIntent(["abc"])).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });

  it("joins parts with NUL so ['ab','c'] and ['a','bc'] differ", async () => {
    expect(await fingerprintIntent(["ab", "c"])).not.toBe(await fingerprintIntent(["a", "bc"]));
    expect(await fingerprintIntent(["a", "b"])).toMatch(/^[0-9a-f]{64}$/);
  });

  it("throws SecureContextRequiredError when SubtleCrypto is missing", async () => {
    vi.stubGlobal("crypto", { randomUUID: () => "x" });
    await expect(fingerprintIntent(["a"])).rejects.toBeInstanceOf(SecureContextRequiredError);
    await expect(fingerprintIntent(["a"])).rejects.toThrow(/HTTPS .*localhost/);
  });

  it("sends no request when SubtleCrypto is missing, and the failure maps to a non-sending display error", async () => {
    let sent = 0;
    const client = createApiClient("http://localhost", ((): Promise<Response> => (sent++, Promise.resolve(new Response("{}", { status: 200 })))) as unknown as typeof fetch);
    vi.stubGlobal("crypto", { randomUUID: () => "11111111-1111-4111-8111-111111111111" });
    const err = await (client as unknown as { POST: (p: string, i: unknown) => Promise<unknown> })
      .POST("/v1/connectors/{id}/validate", { params: { path: { id: "c1" }, header: { "Idempotency-Key": "k-1" } }, body: { a: 1 } })
      .then(() => undefined, (e: unknown) => e);
    expect(err).toBeInstanceOf(SecureContextRequiredError);
    expect(sent).toBe(0);
    expect(toApiError(err).display).toEqual({ status: null, kind: "client", secureContextRequired: true });
  });

  it("still sends requests that carry no Idempotency-Key without SubtleCrypto", async () => {
    let sent = 0;
    const client = createApiClient("http://localhost", ((): Promise<Response> => (sent++, Promise.resolve(new Response("{}", { status: 200 })))) as unknown as typeof fetch);
    vi.stubGlobal("crypto", {});
    await (client as unknown as { GET: (p: string, i?: unknown) => Promise<unknown> }).GET("/v1/me");
    expect(sent).toBe(1);
  });

  it("never stores the request body, keeps the documented bounds, and has no weaker fallback in source", async () => {
    expect(INTENT_MAX_ENTRIES).toBe(200);
    expect(INTENT_TTL_MS).toBe(15 * 60 * 1000);
    const fp = await fingerprintIntent(["ws", "POST", "http://x/y", "", '{"secret":"hunter2"}']);
    expect(fp).not.toContain("hunter2");
    expect(fp).toHaveLength(64);
    const src = (await import("./idempotency?raw")).default as string;
    expect(src).not.toMatch(/cyrb53/);
    expect(src).toMatch(/SHA-256/);
  });
});

describe("secureContextText", () => {
  it("returns the shared actionable text only for a secure-context refusal", async () => {
    const { secureContextText, SECURE_CONTEXT_TEXT } = await import("./errors");
    expect(secureContextText({ status: null, kind: "client", secureContextRequired: true })).toBe(SECURE_CONTEXT_TEXT);
    expect(secureContextText({ status: null, kind: "client" })).toBeUndefined();
    expect(secureContextText(undefined)).toBeUndefined();
  });
});
