import { describe, expect, it } from "vitest";
import { syntheticProblemBody, syntheticScope } from "../testing/fixtures";
import { createApiClient, isErrorEnvelope, toDisplayError, toDisplayErrorFromResponse } from "./client";
import { endpointKey, queryKeys, scopedKey } from "./queryKeys";

describe("toDisplayError", () => {
  it.each([
    [401, "unauthenticated"],
    [403, "forbidden"],
    [404, "not_found"],
    [409, "conflict"],
    [412, "conflict"],
    [428, "conflict"],
    [429, "rate_limited"],
    [503, "unavailable"],
    [500, "server"],
    [400, "client"],
  ] as const)("maps %i to %s", (status, kind) => {
    expect(toDisplayError(status).kind).toBe(kind);
  });

  it("passes through only field and code from field_errors", () => {
    const body = {
      ...syntheticProblemBody,
      field_errors: [
        { field: "config.url", code: "INVALID_URL", message: "internal text" },
        { field: "<script>", code: "X", message: "m" },
        { field: "ok", code: "bad code!", message: "m" },
        "junk",
      ],
    };
    const e = toDisplayError(422, body);
    expect(e.fieldErrors).toEqual([{ field: "config.url", code: "INVALID_URL" }]);
    expect(JSON.stringify(e)).not.toContain("internal text");
  });

  it("omits fieldErrors when absent or when the body is not an envelope", () => {
    expect(toDisplayError(422, syntheticProblemBody)).not.toHaveProperty("fieldErrors");
    expect(toDisplayError(422, { field_errors: [{ field: "a", code: "B" }] })).not.toHaveProperty("fieldErrors");
  });

  it("maps a network failure", () => {
    expect(toDisplayError(null).kind).toBe("network");
  });

  it("exposes only request_id and retry-after, never the body", () => {
    const e = toDisplayError(429, syntheticProblemBody, new Headers({ "retry-after": "7" }));
    expect(e).toEqual({
      status: 429,
      kind: "rate_limited",
      code: "RATE_LIMITED",
      retryable: true,
      requestId: "req-synthetic-0001",
      retryAfterSeconds: 7,
    });
    expect(JSON.stringify(e)).not.toContain("internal detail");
  });

  it("prefers the x-request-id header", () => {
    expect(toDisplayError(500, syntheticProblemBody, new Headers({ "x-request-id": "hdr" })).requestId).toBe("hdr");
  });
});

describe("ErrorEnvelope handling", () => {
  it("accepts only a complete envelope", () => {
    expect(isErrorEnvelope(syntheticProblemBody)).toBe(true);
    expect(isErrorEnvelope({ code: "X", request_id: "r" })).toBe(false);
    expect(isErrorEnvelope(null)).toBe(false);
    expect(isErrorEnvelope("text")).toBe(false);
  });

  it("ignores a body that is not an envelope", () => {
    expect(toDisplayError(500, { request_id: "r", detail: "x" })).toEqual({ status: 500, kind: "server" });
  });

  it("reads the X-Request-ID header and Retry-After from a Response", () => {
    const res = new Response(null, { status: 503, headers: { "X-Request-ID": "hdr-1", "Retry-After": "3" } });
    expect(toDisplayErrorFromResponse(res)).toEqual({ status: 503, kind: "unavailable", requestId: "hdr-1", retryAfterSeconds: 3 });
  });
});

describe("scopedKey", () => {
  it("includes tenant and principal", () => {
    expect(scopedKey(syntheticScope, "runs", { status: "x" })).toEqual([
      "tenant", "tenant-synthetic", "principal", "principal-synthetic", "runs", { status: "x" },
    ]);
  });

  it("refuses an unscoped key", () => {
    expect(() => scopedKey({ tenantId: "", principalId: "p" }, "runs")).toThrow();
  });
});

describe("createApiClient", () => {
  it("builds a client from the generated contract types", () => {
    expect(typeof createApiClient("http://localhost").GET).toBe("function");
  });
});

describe("intent keys are workspace scoped", () => {
  it("reuses a key for a retry in one workspace and never across workspaces", async () => {
    let workspace = "ws-a";
    const keys: string[] = [];
    const fetchImpl = (async (req: Request) => {
      keys.push(req.headers.get("Idempotency-Key") ?? "");
      return new Response(null, { status: 503 });
    }) as unknown as typeof fetch;
    const c = createApiClient("http://localhost", fetchImpl, { getWorkspace: () => workspace });
    const send = (key: string) =>
      c.POST("/v1/connectors/{id}/validate", { params: { path: { id: "c1" }, header: { "Idempotency-Key": key } }, body: { revision_id: "r1" } });
    await send("key-1");
    await send("key-2");
    workspace = "ws-b";
    await send("key-3");
    expect(keys).toEqual(["key-1", "key-1", "key-3"]);
  });
});

describe("typed query keys", () => {
  it("builds scoped keys for endpoints in the contract", () => {
    expect(queryKeys.runs(syntheticScope, { state: "running" })).toEqual([
      "tenant", "tenant-synthetic", "principal", "principal-synthetic", "GET", "/v1/runs", { state: "running" },
    ]);
    expect(queryKeys.run(syntheticScope, "r1").slice(4)).toEqual(["GET", "/v1/runs/{id}", { id: "r1" }]);
  });

  it("rejects a path that is not in the contract at compile time", () => {
    // @ts-expect-error /v1/not-in-contract is not a GET path in contracts/openapi.json
    expect(endpointKey(syntheticScope, "/v1/not-in-contract").slice(4)).toEqual(["GET", "/v1/not-in-contract"]);
  });
});
