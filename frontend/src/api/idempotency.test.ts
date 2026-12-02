import { afterEach, describe, expect, it, vi } from "vitest";
import { createApiClient } from "./client";
import { newIdempotencyKey } from "./idempotency";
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
