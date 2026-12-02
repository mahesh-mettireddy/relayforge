import { describe, expect, it } from "vitest";
import { syntheticProblemBody, syntheticScope } from "../testing/fixtures";
import { createApiClient, toDisplayError } from "./client";
import { scopedKey } from "./queryKeys";

describe("toDisplayError", () => {
  it.each([
    [401, "unauthenticated"],
    [403, "forbidden"],
    [404, "not_found"],
    [409, "conflict"],
    [412, "conflict"],
    [429, "rate_limited"],
    [503, "unavailable"],
    [500, "server"],
    [400, "client"],
  ] as const)("maps %i to %s", (status, kind) => {
    expect(toDisplayError(status).kind).toBe(kind);
  });

  it("maps a network failure", () => {
    expect(toDisplayError(null).kind).toBe("network");
  });

  it("exposes only request_id and retry-after, never the body", () => {
    const e = toDisplayError(429, syntheticProblemBody, new Headers({ "retry-after": "7" }));
    expect(e).toEqual({ status: 429, kind: "rate_limited", requestId: "req-synthetic-0001", retryAfterSeconds: 7 });
    expect(JSON.stringify(e)).not.toContain("internal detail");
  });

  it("prefers the x-request-id header", () => {
    expect(toDisplayError(500, syntheticProblemBody, new Headers({ "x-request-id": "hdr" })).requestId).toBe("hdr");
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
